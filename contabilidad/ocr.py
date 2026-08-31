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


class ExtractorPDF(Extractor):
    """Extrae la capa de texto de un PDF (facturas electrónicas). No es OCR:
    funciona cuando el PDF tiene texto seleccionable, que es el caso de casi
    todas las facturas electrónicas paraguayas."""
    def __init__(self):
        try:
            import pypdf  # noqa: F401
            self.disponible = True
        except Exception:
            self.disponible = False

    def texto(self, ruta: str) -> str:
        import pypdf
        partes = []
        try:
            lector = pypdf.PdfReader(ruta)
            for pag in lector.pages:
                partes.append(pag.extract_text() or "")
        except Exception:
            return ""
        return "\n".join(partes)


class ExtractorTesseract(Extractor):
    def __init__(self):
        try:
            import pytesseract
            from PIL import Image  # noqa: F401
            pytesseract.get_tesseract_version()
            self.disponible = True
        except Exception:
            self.disponible = False

    def texto(self, ruta: str) -> str:
        import pytesseract
        from PIL import Image
        if ruta.lower().endswith(".pdf"):
            try:
                from pdf2image import convert_from_path
                paginas = convert_from_path(ruta, dpi=200)
            except Exception:
                return ""
            return "\n".join(pytesseract.image_to_string(p, lang="spa") for p in paginas)
        return pytesseract.image_to_string(Image.open(ruta), lang="spa")


_EXTRACTOR: Extractor | None = None


def set_extractor(ext: Extractor) -> None:
    """Registra un extractor propio (p. ej. Google Vision o un modelo de visión)."""
    global _EXTRACTOR
    _EXTRACTOR = ext


def _motores(ruta: str) -> list[Extractor]:
    if _EXTRACTOR is not None:
        return [_EXTRACTOR]
    ms: list[Extractor] = []
    if ruta.lower().endswith(".pdf"):
        p = ExtractorPDF()
        if p.disponible:
            ms.append(p)
    t = ExtractorTesseract()
    if t.disponible:
        ms.append(t)
    if not ms:
        raise ErrorOCR(
            "No hay motor de lectura disponible. Para PDFs con texto se usa 'pypdf'; "
            "para fotos/escaneos, 'tesseract-ocr'. O registrá un extractor en la nube.")
    return ms


def extraer(ruta: str) -> dict:
    """Lee la factura (PDF con texto, o foto por OCR) y deduce los campos.

    Devuelve {'texto', 'campos', 'motor'}. Prueba los motores en orden hasta
    obtener un texto con datos reconocibles.
    """
    err = None
    mejor = {"texto": "", "campos": parsear_texto(""), "motor": None}
    for ext in _motores(ruta):
        try:
            txt = ext.texto(ruta)
        except Exception as e:  # noqa: BLE001
            err = e
            continue
        campos = parsear_texto(txt)
        r = {"texto": txt, "campos": campos, "motor": type(ext).__name__}
        if campos.get("confianza", 0) >= 0.4:
            return r
        if campos.get("confianza", 0) > mejor["campos"].get("confianza", 0):
            mejor = r
    if mejor["motor"]:
        return mejor
    raise ErrorOCR(f"No se pudo leer el archivo: {err or 'formato no reconocido'}")


# --------------------------------------------------------------- parser
_RE_RUC = re.compile(r"R\.?U\.?C\.?[^0-9]{0,12}(\d{4,8}\s*-\s*\d)", re.I)
_RE_RUC_TODOS = re.compile(r"\b(\d{5,8}\s*-\s*\d)\b")
_RE_TIMBRADO = re.compile(r"timbrado[^0-9]{0,15}(\d{7,9})", re.I)
_RE_NUMERO = re.compile(r"(?:factura|f)[^0-9]{0,12}?(\d{3}\s*-\s*\d{3}\s*-\s*\d{6,7})", re.I)
_RE_NUMERO2 = re.compile(r"\b(\d{3}-\d{3}-\d{6,7})\b")
_RE_FECHA = re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})\b")
_RE_FECHA_ISO = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_RE_CDC = re.compile(r"\b(\d{44})\b")
_RE_CONTADO = re.compile(r"\bcontado\b", re.I)
_RE_CREDITO = re.compile(r"\bcr[eé]dito\b", re.I)


def _num(s: str) -> float:
    s = s.strip().replace(" ", "").replace("Gs", "").replace("₲", "").strip(".-")
    if not s:
        return 0.0
    # decidir qué es separador de miles y qué decimal
    if "," in s and "." in s:
        # el último que aparece es el decimal
        s = (s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".")
             else s.replace(",", ""))
    elif "," in s:
        # coma sola: decimal si son 1-2 dígitos al final, si no es miles
        s = s.replace(",", ".") if re.search(r",\d{1,2}$", s) else s.replace(",", "")
    else:
        # punto solo: en Gs. casi siempre es miles
        s = s.replace(".", "") if re.search(r"\.\d{3}(\.\d{3})*$", s) or s.count(".") > 1 else s
    try:
        return float(s)
    except ValueError:
        return 0.0


_NUM_TOKEN = r"(\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d{4,}(?:[.,]\d{1,2})?)"


def _monto_cerca(texto: str, *claves: str, minimo: float = 0, tomar_max: bool = False) -> float:
    """Busca el importe que sigue a alguna de las `claves`. Con `tomar_max`
    devuelve el mayor de todas las coincidencias (útil para el total)."""
    valores = []
    for clave in claves:
        for m in re.finditer(clave + r"[^\d\-]{0,40}" + _NUM_TOKEN, texto, re.I):
            v = _num(m.group(1))
            if v > minimo:
                if not tomar_max:
                    return v
                valores.append(v)
    return max(valores) if valores else 0.0


# importe formateado: obliga a tener separador de miles (evita confundir con RUC/timbrado)
_RE_MONTO_FMT = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d{3})+(?:,\d{1,2})?)(?![\d.,\d])")


def _todos_los_montos(texto: str, minimo: float = 1000) -> list[float]:
    vals = [_num(m) for m in _RE_MONTO_FMT.findall(texto)]
    return sorted((v for v in vals if v >= minimo), reverse=True)


_NO_ITEM = re.compile(
    r"total|subtotal|sub-total|iva|liquidaci|timbrado|ruc\b|vto|vence|c[oó]d|"
    r"cantidad|descripci|precio|p\.?\s*unit|importe|fecha|condici|guaran[ií]|son:", re.I)


def _extraer_items(texto: str) -> list[dict]:
    """Heurística: cada línea con una descripción y 1..3 importes es un ítem."""
    items = []
    for linea in (texto or "").splitlines():
        l = linea.strip()
        if len(l) < 6 or _NO_ITEM.search(l):
            continue
        nums = _RE_MONTO_FMT.findall(l)
        if not nums:
            continue
        vals = [_num(n) for n in nums if _num(n) >= 100]
        if not vals:
            continue
        # texto = lo que queda al sacar los números y las cantidades sueltas
        desc = _RE_MONTO_FMT.sub(" ", l)
        desc = re.sub(r"\b\d{1,4}([.,]\d{1,3})?\b", " ", desc)   # cantidades
        desc = re.sub(r"\s{2,}", " ", desc).strip(" .-|")
        if len(desc) < 3 or not re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{3}", desc):
            continue
        # el importe del ítem = el mayor de la línea (suele ser el total de la fila)
        importe = max(vals)
        cant = 1
        mc = re.match(r"^\s*(\d{1,4})\s+[A-Za-z]", l) or re.search(r"\bcant\w*\D{0,3}(\d{1,4})\b", l, re.I)
        if mc:
            try:
                cant = int(mc.group(1))
            except ValueError:
                cant = 1
        items.append({"descripcion": desc[:120], "cantidad": cant,
                      "precio_unitario": round(importe / cant, 2) if cant else importe})
        if len(items) >= 40:
            break
    return items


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
    mi = _RE_FECHA_ISO.search(t)
    if mi:
        y, mo, d_ = mi.groups()
        try:
            campos["fecha"] = date(int(y), int(mo), int(d_)).isoformat(); hits += 1
        except ValueError:
            pass
    if not campos["fecha"]:
        m = _RE_FECHA.search(t)
        if m:
            d_, mo, y = m.groups()
            y = ("20" + y) if len(y) == 2 else y
            try:
                campos["fecha"] = date(int(y), int(mo), int(d_)).isoformat(); hits += 1
            except ValueError:
                pass
    mc = _RE_CDC.search(t)
    if mc:
        campos["cdc"] = mc.group(1); hits += 1
    if _RE_CREDITO.search(t):
        campos["condicion"] = "CREDITO"
    elif _RE_CONTADO.search(t):
        campos["condicion"] = "CONTADO"

    campos["iva_10"] = _monto_cerca(t, r"iva\s*\(?\s*10", r"liquidaci[oó]n.{0,8}10", r"impuesto.{0,8}10", minimo=99)
    campos["iva_5"] = _monto_cerca(t, r"iva\s*\(?\s*5", r"liquidaci[oó]n.{0,8}5", minimo=99)
    campos["gravado_10"] = _monto_cerca(t, r"gravad[ao].{0,6}10", r"grav.{0,6}10", minimo=999)
    campos["gravado_5"] = _monto_cerca(t, r"gravad[ao].{0,6}5", r"grav.{0,6}5", minimo=999)
    campos["exento"] = _monto_cerca(t, r"exent[ao]", minimo=999)
    campos["total"] = _monto_cerca(
        t, r"total\s*del\s*documento", r"total\s*(?:a\s*)?(?:pagar|abonar)",
        r"total\s*general", r"total\s*factura", r"importe\s*total", r"neto\s*a\s*pagar",
        r"total\s*(?:de\s*la\s*)?operaci[oó]n", r"total\s*(?:gs|g[uú]aran|₲|\$)",
        r"\btotal\b", minimo=999, tomar_max=True)
    montos = _todos_los_montos(t)
    if not campos["total"] and montos:
        # sin etiqueta reconocible: el total suele ser el número más grande de la factura
        campos["total"] = montos[0]
    elif campos["total"] and montos and montos[0] > campos["total"] * 1.05:
        # hay un número mayor que el "total" etiquetado -> probablemente ESE es el total
        campos["total"] = montos[0]
    if campos["total"]:
        hits += 1

    # coherencia: el desglose (gravado + IVA + exento) debería sumar el total
    desglose = (campos["gravado_10"] + campos["iva_10"] + campos["gravado_5"]
                + campos["iva_5"] + campos["exento"])
    if campos["total"] and (not desglose or abs(desglose - campos["total"]) > campos["total"] * 0.03):
        # el desglose no cierra: reconstruir asumiendo 10% incluido en el total
        campos["gravado_10"] = round(campos["total"] / 1.10, 2)
        campos["iva_10"] = round(campos["total"] - campos["gravado_10"], 2)
        campos["gravado_5"] = campos["iva_5"] = campos["exento"] = 0.0
    elif desglose and not campos["total"]:
        campos["total"] = round(desglose, 2)
        hits += 1

    # ítems (líneas de detalle)
    its = _extraer_items(t)
    suma_items = sum(i["cantidad"] * i["precio_unitario"] for i in its)
    campos["items"] = []
    if its and campos["total"] and suma_items:
        # aceptar si la suma del detalle se acerca al total (con o sin IVA: hasta 13%)
        if abs(suma_items - campos["total"]) <= campos["total"] * 0.13:
            factor = campos["total"] / suma_items      # escalar para que sume EXACTO el total
            for i in its:
                i["precio_unitario"] = round(i["precio_unitario"] * factor, 2)
            campos["items"] = its
    elif its and not campos["total"] and suma_items:
        campos["items"] = its
        campos["total"] = round(suma_items, 2)
        hits += 1

    campos["confianza"] = round(min(1.0, hits / 5), 2)
    return campos
