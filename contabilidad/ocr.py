"""Lectura de facturas por foto (OCR).

Flujo:
    1. El contador saca una foto / sube el PDF de la factura.
    2. `extraer(ruta)` obtiene el texto (motor OCR) y `parsear_texto(texto)` deduce
       los campos: RUC, timbrado, número, fecha, gravadas 10%/5%, exentas, IVA, total.
    3. El sistema devuelve un borrador que el contador revisa y confirma; recién
       ahí se registra la factura (`contabilidad.facturas.registrar`).

Motores de OCR (se elige el primero disponible):
    - `pytesseract` + binario `tesseract` (local, gratuito) — se instala aparte.
    - Un extractor en la nube (Google Vision, AWS Textract, modelo de visión):
      implementar la clase `Extractor` y registrarla con `set_extractor(...)`.

Si no hay ningún motor, `extraer` avisa y el contador completa los campos a mano
(la imagen igual queda adjunta a la factura).
"""
from __future__ import annotations

import re
from datetime import date

IVA_10, IVA_5 = 0.10, 0.05


class ErrorOCR(Exception):
    pass


# --------------------------------------------------------------- motor
class Extractor:
    """Interfaz: recibe la ruta de una imagen/PDF y devuelve el texto plano."""
    disponible = False

    def texto(self, ruta: str) -> str:
        raise NotImplementedError


class ExtractorTesseract(Extractor):
    def __init__(self):
        try:
            import pytesseract  # noqa: F401
            from PIL import Image  # noqa: F401
            self.disponible = True
        except Exception:
            self.disponible = False

    def texto(self, ruta: str) -> str:
        import pytesseract
        from PIL import Image
        return pytesseract.image_to_string(Image.open(ruta), lang="spa")


_EXTRACTOR: Extractor | None = None


def set_extractor(ext: Extractor) -> None:
    """Registra un extractor propio (p. ej. Google Vision o un modelo de visión)."""
    global _EXTRACTOR
    _EXTRACTOR = ext


def _motor() -> Extractor:
    if _EXTRACTOR is not None:
        return _EXTRACTOR
    t = ExtractorTesseract()
    if t.disponible:
        return t
    raise ErrorOCR(
        "No hay motor de OCR instalado. Instale 'pytesseract' + el binario 'tesseract', "
        "o registre un extractor en la nube con contabilidad.ocr.set_extractor(...).")


def extraer(ruta: str) -> dict:
    """Devuelve {'texto': ..., 'campos': {...}, 'motor': ...}."""
    ext = _motor()
    txt = ext.texto(ruta)
    return {"texto": txt, "campos": parsear_texto(txt), "motor": type(ext).__name__}


# --------------------------------------------------------------- parser
_RE_RUC = re.compile(r"R\.?U\.?C\.?[^0-9]{0,12}(\d{4,8}\s*-\s*\d)", re.I)
_RE_RUC_TODOS = re.compile(r"\b(\d{5,8}\s*-\s*\d)\b")
_RE_TIMBRADO = re.compile(r"timbrado[^0-9]{0,15}(\d{7,9})", re.I)
_RE_NUMERO = re.compile(r"(?:factura|f)[^0-9]{0,12}?(\d{3}\s*-\s*\d{3}\s*-\s*\d{6,7})", re.I)
_RE_NUMERO2 = re.compile(r"\b(\d{3}-\d{3}-\d{6,7})\b")
_RE_FECHA = re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})\b")
_RE_CONTADO = re.compile(r"\bcontado\b", re.I)
_RE_CREDITO = re.compile(r"\bcr[eé]dito\b", re.I)


def _num(s: str) -> float:
    s = s.strip().replace(" ", "").rstrip(".").rstrip("-")
    # formato PY: el punto es separador de miles (₲ sin decimales); la coma, decimal
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _monto_cerca(texto: str, *claves: str) -> float:
    for clave in claves:
        m = re.search(clave + r"[^0-9\-]{0,25}([\d.,]{3,})", texto, re.I)
        if m:
            v = _num(m.group(1))
            if v:
                return v
    return 0.0


def parsear_texto(texto: str) -> dict:
    """Extrae los campos de una factura paraguaya a partir del texto OCR.

    Devuelve también `ruc_emisor` (quien emitió, arriba del comprobante) y
    `ruc_receptor` (el cliente). `ruc` = `ruc_emisor` por compatibilidad.
    """
    t = texto or ""
    campos: dict = {"ruc": None, "ruc_emisor": None, "ruc_receptor": None,
                    "nombre_emisor": None, "nombre_receptor": None,
                    "timbrado": None, "numero": None, "fecha": None,
                    "condicion": None, "gravado_10": 0.0, "iva_10": 0.0,
                    "gravado_5": 0.0, "iva_5": 0.0, "exento": 0.0, "total": 0.0,
                    "confianza": 0.0}
    hits = 0

    # el RUC del emisor suele estar en el encabezado (primer tercio del texto)
    rucs = [re.sub(r"\s", "", x) for x in _RE_RUC_TODOS.findall(t)]
    m = _RE_RUC.search(t)
    if m:
        campos["ruc_emisor"] = re.sub(r"\s", "", m.group(1)); hits += 1
    elif rucs:
        campos["ruc_emisor"] = rucs[0]; hits += 1
    # el receptor: el primer RUC distinto del emisor
    for r in rucs:
        if r != campos["ruc_emisor"]:
            campos["ruc_receptor"] = r
            break
    campos["ruc"] = campos["ruc_emisor"]
    m = _RE_TIMBRADO.search(t)
    if m:
        campos["timbrado"] = m.group(1); hits += 1
    m = _RE_NUMERO.search(t) or _RE_NUMERO2.search(t)
    if m:
        campos["numero"] = re.sub(r"\s", "", m.group(1)); hits += 1
    m = _RE_FECHA.search(t)
    if m:
        d_, mo, y = m.groups()
        y = ("20" + y) if len(y) == 2 else y
        try:
            campos["fecha"] = date(int(y), int(mo), int(d_)).isoformat(); hits += 1
        except ValueError:
            pass
    if _RE_CREDITO.search(t):
        campos["condicion"] = "CREDITO"
    elif _RE_CONTADO.search(t):
        campos["condicion"] = "CONTADO"

    campos["iva_10"] = _monto_cerca(t, r"iva\s*\(?\s*10", r"liquidaci[oó]n.*10", r"10\s*%")
    campos["iva_5"] = _monto_cerca(t, r"iva\s*\(?\s*5", r"5\s*%")
    campos["gravado_10"] = _monto_cerca(t, r"gravad[ao].*10", r"grav.*10")
    campos["gravado_5"] = _monto_cerca(t, r"gravad[ao].*5")
    campos["exento"] = _monto_cerca(t, r"exent[ao]")
    campos["total"] = _monto_cerca(t, r"total\s*a\s*pagar", r"total\s*general", r"total\s*factura", r"\btotal\b")
    if campos["total"]:
        hits += 1

    # si tenemos total pero no el desglose, asumir 10% incluido
    if campos["total"] and not (campos["gravado_10"] or campos["gravado_5"] or campos["exento"]):
        campos["gravado_10"] = round(campos["total"] / 1.10, 2)
        campos["iva_10"] = round(campos["total"] - campos["gravado_10"], 2)

    campos["confianza"] = round(min(1.0, hits / 5), 2)
    return campos
