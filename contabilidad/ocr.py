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

IAs en equipo:
    Todas las IA gratis configuradas (Gemini y las compatibles con OpenAI: Groq,
    OpenRouter, Mistral) leen la MISMA foto en paralelo. `_combinar` se queda
    con la lectura más sólida (la que coincide en el total con las demás) y
    decide RUC, timbrado, número y fecha por mayoría. Si las IAs no coinciden,
    se avisa qué revisar. Anthropic (pago) solo entra si las gratis no alcanzan.

Cupo (cuántas fotos se pueden leer):
    Cada proveedor acepta varias claves separadas por coma y se reparten por
    turno; cada (clave, modelo) tiene su propio cupo. Un modelo que contesta
    429 (sin cupo) queda "en espera" un rato y se saltea sin perder tiempo,
    así el resto del cupo se aprovecha entero.
"""
from __future__ import annotations

import base64
import copy
import functools
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import uuid
from datetime import date

IVA_10, IVA_5 = 0.10, 0.05

# modelo de visión (Anthropic) para facturas manuscritas / de talonario preimpreso
_VISION_KEY: str | None = None
_VISION_MODELO = "claude-sonnet-5"
_VISION_WORKSPACE: str | None = None   # solo hace falta para claves ligadas a la identidad

# modelo de visión gratis (Google Gemini). "flash-latest" apunta siempre al
# flash estable vigente sin tener que actualizar el nombre.
_GEMINI_KEY: str | None = None
# "flash-lite" primero: es rápido (~8 s) y suficiente para la mayoría de las
# facturas. Si falla (incluido 429 = sin cupo) o queda con poca confianza, se
# escala al siguiente de esta lista. Configurable con ocr_gemini_modelo.
_GEMINI_MODELO = "gemini-flash-lite-latest"
# Cada nombre de esta lista tiene su PROPIO cupo de RPM en Google AI Studio
# (verificado 2026-09-16: p. ej. 2.5 Flash Lite=10 RPM, 3.1 Flash Lite=15 RPM,
# separado del que usan los alias "-latest") — encadenar varios multiplica la
# capacidad real disponible antes de caer al respaldo pago (Anthropic). Se
# excluyen a propósito los modelos que no sirven para esto: TTS, "Live"
# (streaming de audio/video), Embedding, generación de imagen/video
# ("Nano Banana"/"Veo"), fundamentación de búsqueda, y Gemma (otra familia).
_GEMINI_FALLBACKS = [
    "gemini-flash-latest",
    "gemini-2.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
    "gemini-3.5-flash",
]
# umbral: si flash-lite devuelve menos que esto, se reintenta con el modelo grande
_GEMINI_ESCALA = 0.75
# Tope por intento: el endpoint /facturas/ocr tiene que responder antes de que lo
# corte el navegador o el proxy de Render (~100 s). Con 2 modelos: ~90 s peor caso.
_GEMINI_TIMEOUT = int(os.environ.get("ARANDUKA_GEMINI_TIMEOUT", "34"))
# Groq (y otras APIs detrás de Cloudflare) rechazan con 403 el User-Agent por
# defecto "Python-urllib/x.y", aunque la clave sea válida. Mandar uno propio.
_USER_AGENT = "Aranduka-OCR/1.0"


def configurar_vision(api_key: str | None, modelo: str | None = None,
                      workspace: str | None = None) -> None:
    """Activa la lectura con modelo de visión de Anthropic. `api_key` vacío la desactiva."""
    global _VISION_KEY, _VISION_MODELO, _VISION_WORKSPACE
    _VISION_KEY = (api_key or "").strip() or None
    _VISION_WORKSPACE = (workspace or "").strip() or None
    if modelo:
        _VISION_MODELO = modelo


_GEMINI_KEYS: list[str] = []


def _claves(texto: str | None) -> list[str]:
    """'k1, k2 k3' -> ['k1', 'k2', 'k3'] (sin repetidas, en orden)."""
    return list(dict.fromkeys(k for k in re.split(r"[,;\s]+", texto or "") if k))


def configurar_gemini(api_key: str | None, modelo: str | None = None) -> None:
    """Activa la lectura con Google Gemini (tier gratis). `api_key` vacío la desactiva.
    Acepta varias claves separadas por coma: se reparten por turno y cada una suma su cupo."""
    global _GEMINI_KEY, _GEMINI_KEYS, _GEMINI_MODELO
    _GEMINI_KEYS = _claves(api_key)
    _GEMINI_KEY = _GEMINI_KEYS[0] if _GEMINI_KEYS else None
    if modelo:
        _GEMINI_MODELO = modelo


# ------------------------------------------------- IAs gratis compatibles con OpenAI
# Todas reciben la foto como data-URI en el formato de chat de OpenAI. Los
# modelos son configurables por variable de entorno (lista separada por coma)
# porque los proveedores cambian los nombres de sus modelos gratis seguido:
# si uno ya no existe (404) se saltea solo y se prueba el siguiente.
_LIBRES_CATALOGO: dict[str, dict] = {
    "Groq": {
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "env": ("ARANDUKA_GROQ_API_KEY", "GROQ_API_KEY"),
        "env_modelos": "ARANDUKA_GROQ_MODELOS",
        # docs de Groq (console.groq.com/docs/vision), verificado 2026-11-30
        "modelos": ["qwen/qwen3.8-27b"],
    },
    "OpenRouter": {
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "env": ("ARANDUKA_OPENROUTER_API_KEY", "OPENROUTER_API_KEY"),
        "env_modelos": "ARANDUKA_OPENROUTER_MODELOS",
        # "openrouter/free" elige solo entre los gratis que aceptan imágenes;
        # después, gratis con visión listados el 2026-11-29
        "modelos": ["openrouter/free", "google/gemma-4-31b-it:free",
                    "nvidia/nemotron-3.5-super-vl:free"],
    },
    "Mistral": {
        "url": "https://api.mistral.ai/v1/chat/completions",
        "env": ("ARANDUKA_MISTRAL_API_KEY", "MISTRAL_API_KEY"),
        "env_modelos": "ARANDUKA_MISTRAL_MODELOS",
        # mistral-small acepta imágenes; confirmar el nombre vigente en su consola
        "modelos": ["mistral-small-latest", "pixtral-12b-latest"],
    },
}
_LIBRES: dict[str, dict] = {}       # los activos: nombre -> {url, claves, modelos}


def claves_del_entorno(nombres, entorno: dict | None = None) -> str:
    """Todas las claves de esas variables, también las numeradas: además de
    ARANDUKA_GEMINI_API_KEY se leen ARANDUKA_GEMINI_API_KEY1, _2, …, que es como
    las carga la gente en Render cuando tiene más de una. Devuelve 'k1,k2,…'."""
    env = os.environ if entorno is None else entorno
    vals = []
    for n in nombres:
        vals.append(env.get(n, ""))
        numeradas = sorted((k for k in env if re.fullmatch(re.escape(n) + r"_?\d+", k)),
                           key=lambda k: int(re.search(r"\d+$", k).group()))
        vals += [env.get(k, "") for k in numeradas]
    return ",".join(_claves(" ".join(vals)))


def configurar_libres(activo: bool = True, entorno: dict | None = None) -> None:
    """Activa las IA gratis compatibles con OpenAI que tengan clave en el entorno."""
    _LIBRES.clear()
    if not activo:
        return
    env = os.environ if entorno is None else entorno
    for nombre, p in _LIBRES_CATALOGO.items():
        claves = _claves(claves_del_entorno(p["env"], env))
        if not claves:
            continue
        modelos = _claves(env.get(p["env_modelos"], "")) or list(p["modelos"])
        _LIBRES[nombre] = {"url": p["url"], "claves": claves, "modelos": modelos}


# ------------------------------------------------- prueba de claves (diagnóstico)
_URL_MODELOS = {
    "Gemini": "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000",
    "Groq": "https://api.groq.com/openai/v1/models",
    "OpenRouter": "https://openrouter.ai/api/v1/key",       # valida la clave
    "Mistral": "https://api.mistral.ai/v1/models",
    "Anthropic": "https://api.anthropic.com/v1/models?limit=1000",
}


def _probar_una(prov: str, clave: str, modelos: list[str], timeout: float = 15) -> dict:
    """Un pedido liviano (listar modelos) para saber si la clave sirve. No gasta
    cupo de lectura. Devuelve {estado, detalle, modelos_faltantes} sin la clave."""
    import urllib.request
    hdr = {"Accept": "application/json", "User-Agent": _USER_AGENT}
    if prov == "Gemini":
        hdr["x-goog-api-key"] = clave
    elif prov == "Anthropic":
        hdr.update({"x-api-key": clave, "anthropic-version": "2023-06-01"})
        if _VISION_WORKSPACE:
            hdr["anthropic-workspace-id"] = _VISION_WORKSPACE
    else:
        hdr["Authorization"] = f"Bearer {clave}"
    try:
        req = urllib.request.Request(_URL_MODELOS[prov], headers=hdr)
        cuerpo = json.loads(urllib.request.urlopen(req, timeout=timeout).read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = e.read()[:200].decode(errors="replace")
        except Exception:  # noqa: BLE001
            msg = ""
        estado = {400: "clave inválida", 401: "clave inválida", 403: "sin permiso",
                  429: "sin cupo ahora"}.get(e.code, f"error HTTP {e.code}")
        return {"estado": estado, "detalle": re.sub(r"\s+", " ", msg)[:160]}
    except Exception as e:  # noqa: BLE001
        return {"estado": "sin conexión", "detalle": f"{type(e).__name__}: {str(e)[:120]}"}
    out = {"estado": "ok"}
    lista = cuerpo.get("models") or cuerpo.get("data")
    if isinstance(lista, list) and modelos:
        ids = {str(m.get("id") or m.get("name") or "").removeprefix("models/") for m in lista
               if isinstance(m, dict)}
        faltan = [m for m in modelos if m not in ids and not m.endswith("-latest")
                  and m != "openrouter/free"]
        if faltan:
            out["modelos_que_no_existen"] = faltan
    return out


def probar_claves() -> dict:
    """Prueba cada clave configurada (Gemini, Groq, OpenRouter, Mistral, Anthropic).
    Para el diagnóstico: dice cuál anda y cuál no, sin mostrar las claves."""
    tareas = []
    gem_mod = [_GEMINI_MODELO] + [m for m in _GEMINI_FALLBACKS if m != _GEMINI_MODELO]
    for i, k in enumerate(_GEMINI_KEYS, 1):
        tareas.append(("Gemini", i, k, gem_mod))
    for nombre, p in _LIBRES.items():
        for i, k in enumerate(p["claves"], 1):
            tareas.append((nombre, i, k, p["modelos"]))
    if _VISION_KEY:
        tareas.append(("Anthropic", 1, _VISION_KEY, [_VISION_MODELO]))
    if not tareas:
        return {}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(8, len(tareas))) as ex:
        res = list(ex.map(lambda t: (t[0], t[1], _probar_una(t[0], t[2], t[3])), tareas))
    out: dict = {}
    for prov, i, r in res:
        out.setdefault(prov, {})[f"clave {i}"] = r
    return out


# ------------------------------------------------- cupo: turnos y espera ante 429
_ENFRIA_429 = int(os.environ.get("ARANDUKA_OCR_ESPERA_429", "60"))
_ENFRIADO: dict[str, float] = {}     # ranura -> momento (monotonic) en que vuelve
_TURNO: dict[str, int] = {}
_CUPO_LOCK = threading.Lock()


def _huella(clave: str) -> str:
    return hashlib.sha256(clave.encode()).hexdigest()[:10]


def _enfriar(ranura: str, segundos: float) -> None:
    with _CUPO_LOCK:
        _ENFRIADO[ranura] = time.monotonic() + segundos


def _enfriado(ranura: str) -> bool:
    with _CUPO_LOCK:
        hasta = _ENFRIADO.get(ranura)
        if hasta is None:
            return False
        if hasta <= time.monotonic():
            del _ENFRIADO[ranura]
            return False
        return True


def _en_turno(prov: str, claves: list[str]) -> list[str]:
    """Las claves rotadas: cada foto arranca por una clave distinta, así el
    trabajo se reparte y se suman los cupos de todas."""
    if len(claves) <= 1:
        return list(claves)
    with _CUPO_LOCK:
        i = _TURNO.get(prov, 0)
        _TURNO[prov] = i + 1
    i %= len(claves)
    return claves[i:] + claves[:i]


# Uso por día y por IA (en memoria: se reinicia con el servidor). Sirve para ver
# cuánto cupo gratis se está gastando y cuándo una IA se queda sin cupo.
_USO: dict[str, dict[str, dict[str, int]]] = {}


def _contar(prov: str, que: str) -> None:
    hoy = date.today().isoformat()
    with _CUPO_LOCK:
        dia = _USO.setdefault(hoy, {})
        for viejo in sorted(_USO)[:-7]:          # se guardan los últimos 7 días
            _USO.pop(viejo, None)
        c = dia.setdefault(prov, {"lecturas": 0, "sin_cupo": 0, "errores": 0})
        c[que] = c.get(que, 0) + 1


def uso_ias() -> dict:
    """{fecha: {IA: {lecturas, sin_cupo, errores}}} de los últimos días."""
    with _CUPO_LOCK:
        return {d: {p: dict(c) for p, c in v.items()} for d, v in sorted(_USO.items())}


def estado_ias() -> dict:
    """Para el diagnóstico: qué IAs están activas y cuántas ranuras están en espera."""
    def _info(prov, claves, modelos):
        ranuras = [f"{prov}|{_huella(k)}|{m}" for k in claves for m in modelos]
        espera = sum(1 for r in ranuras if _enfriado(r) or _enfriado(r.rsplit("|", 1)[0]))
        return {"claves": len(claves), "modelos": len(modelos),
                "ranuras": len(ranuras), "en_espera": espera}
    out = {}
    if _GEMINI_KEYS:
        out["Gemini"] = _info("Gemini", _GEMINI_KEYS,
                              [_GEMINI_MODELO] + [m for m in _GEMINI_FALLBACKS if m != _GEMINI_MODELO])
    for nombre, p in _LIBRES.items():
        out[nombre] = _info(nombre, p["claves"], p["modelos"])
    if _VISION_KEY:
        out["Anthropic (pago, respaldo)"] = {"claves": 1, "modelos": 1,
                                              "en_espera": 1 if paga_pausada() else 0,
                                              "sin_credito": paga_pausada()}
    return out


# Plan de cuentas de la empresa que se le pasa al modelo para que elija el código
# exacto de la cuenta de gasto/ingreso (no solo un rubro genérico).
_CUENTAS_HINT: str = ""
_CUENTAS_CODIGOS: set[str] = set()


def configurar_cuentas(cuentas: list[dict] | None) -> None:
    """`cuentas`: filas {codigo, nombre, naturaleza} imputables de gasto/ingreso.
    El modelo devolverá `cuenta_sugerida` con uno de esos códigos."""
    global _CUENTAS_HINT, _CUENTAS_CODIGOS
    cuentas = cuentas or []
    _CUENTAS_CODIGOS = {str(c["codigo"]) for c in cuentas}
    if not cuentas:
        _CUENTAS_HINT = ""
        return
    lineas = "\n".join(f"  {c['codigo']}  {c['nombre']}  ({c['naturaleza'].lower()})"
                       for c in cuentas)
    _CUENTAS_HINT = (
        "\n\nPLAN DE CUENTAS de esta empresa (elegí la contrapartida más adecuada "
        "según el detalle de la factura):\n" + lineas +
        "\n\nAgregá al JSON la clave \"cuenta_sugerida\" con el CÓDIGO exacto de la "
        "cuenta de gasto (si es compra) o de ingreso (si es venta) de esa lista. "
        "Si ninguna encaja bien, poné null.")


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
        self._lang = None
        try:
            import pytesseract
            from PIL import Image  # noqa: F401
            pytesseract.get_tesseract_version()
            try:
                langs = set(pytesseract.get_languages(config=""))
            except Exception:
                langs = set()
            self._lang = "spa" if "spa" in langs else ("eng" if "eng" in langs else None)
            self.disponible = True
        except Exception:
            self.disponible = False

    def _ocr(self, img) -> str:
        import pytesseract
        # enderezar: Tesseract detecta la orientación (foto rotada / boca abajo)
        try:
            osd = pytesseract.image_to_osd(img)
            rot = int(re.search(r"Rotate:\s*(\d+)", osd).group(1))
            if rot:
                img = img.rotate(-rot, expand=True)
        except Exception:
            pass
        for lang in ([self._lang] if self._lang else []) + [None]:
            try:
                return pytesseract.image_to_string(img, lang=lang) if lang \
                    else pytesseract.image_to_string(img)
            except Exception:
                continue
        return ""

    def texto(self, ruta: str) -> str:
        from PIL import Image
        if ruta.lower().endswith(".pdf"):
            try:
                from pdf2image import convert_from_path
                paginas = convert_from_path(ruta, dpi=200)
            except Exception:
                return ""
            return "\n".join(self._ocr(p) for p in paginas)
        img = _abrir_imagen(ruta) or Image.open(ruta)
        txt = self._ocr(img)
        if parsear_texto(txt).get("confianza", 0) >= 0.6:
            return txt
        # foto con sombras/arrugas: Tesseract lee mucho mejor la versión "escaneada"
        try:
            otro = self._ocr(_mejorar(img))
        except Exception:  # noqa: BLE001
            return txt
        return otro if parsear_texto(otro).get("confianza", 0) > \
            parsear_texto(txt).get("confianza", 0) else txt


_MEDIA = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
          ".webp": "image/webp", ".gif": "image/gif", ".pdf": "application/pdf"}

_PROMPT_VISION = """\
Sos un asistente contable en Paraguay. En la imagen hay una factura: puede ser un \
KuDE (representación gráfica de factura electrónica), un talonario preimpreso o una \
factura **escrita a mano**. Extraé TODOS los datos con máxima precisión. Devolvé \
ÚNICAMENTE un objeto JSON (sin texto adicional, sin ```), con estas claves:

- "ruc_emisor": RUC de quien EMITE la factura (con dígito verificador, ej "80012345-6") o null
- "nombre_emisor": razón social del emisor o null
- "ruc_receptor": RUC del cliente o null
- "nombre_receptor": nombre del cliente o null
- "timbrado": número de timbrado (solo dígitos) o null
- "numero": número de factura formato "001-001-0000123" o null
- "fecha": fecha en formato "AAAA-MM-DD" o null
- "condicion": "CONTADO" o "CREDITO" o null
- "cdc": los 44 dígitos del CDC si es factura electrónica, o null
- "moneda": la moneda de la factura ("PYG" si es en guaraníes, "USD" si es en dólares, \
etc.; en el KuDE figura como "Moneda: ...") o null
- "tipo_cambio": el tipo de cambio impreso si la factura es en moneda extranjera, TEXTO, o null
- "items": lista con TODOS los renglones del detalle, uno por línea, cada uno:
    { "descripcion",
      "cantidad" (TEXTO, tal cual figura),
      "precio_unitario" (TEXTO, precio unitario CON IVA incluido, tal cual figura; null si no está),
      "importe" (TEXTO, el importe / "valor de venta" del renglón CON IVA, tal cual figura),
      "iva_tasa" (0.1, 0.05 o 0 según la columna del renglón) }
  Copiá cada renglón visible aunque falte algún dato. No inventes ni resumas.
- "gravado_5", "gravado_10": base gravada (sin IVA) de cada tasa, TEXTO
- "iva_5", "iva_10": el IVA de cada tasa que figura en "LIQUIDACIÓN IVA" / "TOTAL IVA", TEXTO
- "exento": monto exento, TEXTO
- "total": el importe FINAL con IVA incluido (= "TOTAL DE LA OPERACIÓN" / "TOTAL A PAGAR" / "TOTAL GENERAL"), TEXTO
- "rubro": clasificá el gasto/ingreso en UNA de estas palabras exactas según el detalle:
    mercaderia, servicios_basicos, alquiler, honorarios, utiles_libreria, combustible,
    flete, publicidad, mantenimiento, seguros, intereses, bien_de_uso, rodado, sueldos,
    impuestos, venta_mercaderia, venta_servicios, otros
  (servicios_basicos = luz/agua/teléfono/internet; bien_de_uso = muebles/equipos/máquinas;
   rodado = vehículos; si es una venta usá venta_* ; si dudás, "otros")
- "confianza": tu confianza global de 0 a 1 (bajala si la letra es difícil o hay campos ilegibles)

NÚMEROS (clave — no te equivoques):
- En Paraguay el PUNTO "." y la COMA "," son separadores de MILES. El guaraní NO tiene \
centavos ni decimales. "20.811.600" son veinte millones; "2.460" son dos mil cuatrocientos sesenta.
- Devolvé cada importe como TEXTO EXACTO como aparece impreso (ej "20.811.600"). \
NO lo conviertas a número, NO le saques ni le agregues dígitos.
- EXCEPCIÓN: si la factura es en moneda extranjera (Moneda: USD, dólares), los \
importes SÍ tienen decimales con coma ("8.005,14" son ocho mil cinco con 14 \
centavos). Copialos igual, tal cual figuran, con su coma decimal, y NO los pases a guaraníes.
- El "numero" es el de la FACTURA (al lado de "Factura electrónica N°"), no el de \
una "Remisión asociada" ni el de una orden de compra.

ESTRUCTURA DEL KuDE (factura electrónica):
- Las columnas "Valor de Venta" (Exentas / 5% / 10%) YA INCLUYEN el IVA.
- "TOTAL DE LA OPERACIÓN" / "TOTAL GENERAL" es el importe final con IVA -> ése es "total".
- "LIQUIDACIÓN IVA (10%)" / "TOTAL IVA" es cuánto IVA hay DENTRO del total; NO se suma aparte.
- Entonces: gravado_10 = (valor de venta al 10%) menos (iva_10);  total = suma de los "valor de venta".

OTRAS REGLAS:
- La FECHA en Paraguay es DÍA/MES/AÑO (con "/" o "-"): "01/09/2026" y "04-08-2026" \
son 1 de septiembre y 4 de agosto -> "2026-09-01" y "2026-08-04". El primer número \
es el DÍA, nunca el mes.
- Si un campo no está o es ilegible, poné null.
- En facturas manuscritas leé también los renglones escritos a mano, uno por uno.
- La foto puede estar ROTADA, boca abajo, torcida, con sombra o sucia: igual leela \
(rotala mentalmente si hace falta) y sacá TODOS los ítems. No devuelvas 'items' vacío \
si en la imagen hay una tabla de renglones.
"""


# Anthropic (pago) sin crédito: cada llamada fallaba igual y gastaba tiempo de la
# foto. Se pausa una hora; el estado de las IA lo muestra.
_PAGA_PAUSADA_HASTA = 0.0
_PAUSA_SIN_CREDITO = 3600


def paga_pausada() -> bool:
    return time.monotonic() < _PAGA_PAUSADA_HASTA


def _vision_campos(ruta: str, insistir_items: bool = False) -> dict:
    try:
        return _vision_campos_(ruta, insistir_items)
    except Exception as e:  # noqa: BLE001
        texto = str(e).lower()
        if "credit balance" in texto or "billing" in texto or "insufficient" in texto:
            global _PAGA_PAUSADA_HASTA
            _PAGA_PAUSADA_HASTA = time.monotonic() + _PAUSA_SIN_CREDITO
            raise ErrorOCR("Anthropic sin crédito: se pausa una hora (cargá saldo en "
                           "console.anthropic.com para volver a usarla)") from e
        raise


def _vision_campos_(ruta: str, insistir_items: bool = False) -> dict:
    import anthropic

    # Misma preparación que Gemini: el modelo NO lee la orientación EXIF (una foto
    # de celular "de costado" le llega de costado) y una foto de 12 MP pasa el
    # límite de tamaño por imagen de la API.
    datos, media = _bytes_y_media(ruta)
    if media not in _MEDIA.values():
        raise ErrorOCR(f"Formato no soportado por el modelo de visión: {os.path.splitext(ruta)[1]}")
    b64 = base64.standard_b64encode(datos).decode()
    tipo_bloque = "document" if media == "application/pdf" else "image"
    bloque = {"type": tipo_bloque,
              "source": {"type": "base64", "media_type": media, "data": b64}}

    prompt = _PROMPT_VISION + _CUENTAS_HINT
    if insistir_items:
        prompt += ("\n\nIMPORTANTE: mirá con atención la TABLA DE DETALLE / RENGLONES y "
                   "cargá CADA fila en 'items'. No devuelvas 'items' vacío si hay renglones.")
    _hdrs = {"anthropic-workspace-id": _VISION_WORKSPACE} if _VISION_WORKSPACE else None
    # con tope: sin timeout el SDK espera hasta 10 minutos y el endpoint se cuelga
    cli = anthropic.Anthropic(api_key=_VISION_KEY, default_headers=_hdrs, timeout=_TIMEOUT_PAGA,
                              max_retries=0)
    msg = cli.messages.create(
        model=_VISION_MODELO, max_tokens=2000,
        messages=[{"role": "user", "content": [bloque, {"type": "text", "text": prompt}]}],
    )
    txt = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        raise ErrorOCR("El modelo de visión no devolvió JSON")
    return _normalizar_vision(json.loads(m.group(0)))


# Lado mayor con el que se manda la foto: es el máximo que leen los modelos de
# visión actuales (más grande lo achican igual y solo suma peso a la subida).
_LADO_MAX = 2576


def _abrir_imagen(ruta: str):
    """La foto derecha (orientación EXIF aplicada) y en RGB, o None si no es imagen."""
    if ruta.lower().endswith(".pdf"):
        return None
    try:
        from PIL import Image, ImageOps
        img = Image.open(ruta)
        return ImageOps.exif_transpose(img).convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def _bytes_y_media(ruta: str) -> tuple[bytes, str]:
    ext = os.path.splitext(ruta)[1].lower()
    with open(ruta, "rb") as fh:
        datos = fh.read()
    if ext == ".pdf":
        return datos, "application/pdf"
    # La imagen pasa por PIL solo para lo indispensable: corregir la orientación
    # EXIF (fotos de celular de costado) y achicar las gigantes. NO se toca el
    # contraste ni la nitidez en la primera lectura: realzar de más hace que el
    # modelo confunda los separadores de miles con decimales (leía "20.811.600"
    # como "20811,6"). El realce queda para el reintento (ver _mejorar).
    img = _abrir_imagen(ruta)
    if img is None:
        return datos, _MEDIA.get(ext) or "image/jpeg"
    import io
    from PIL import Image
    if max(img.size) > _LADO_MAX:
        img.thumbnail((_LADO_MAX, _LADO_MAX), Image.LANCZOS)
    buf = io.BytesIO()
    # JPEG de alta calidad: un PNG de una foto de 12 MP pesa 8-10 MB y pasa el
    # límite por imagen; con q=92 queda en 1-2 MB sin artefactos sobre el texto.
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue(), "image/jpeg"


# Umbrales calibrados con fotos de prueba (nítida ~0.45, desenfoque leve ~0.53,
# movida/fuera de foco >= 0.7). Ver calidad_imagen.
_BORROSA = 0.68
_OSCURA = 90
_LADO_MIN = 900


def calidad_imagen(img) -> list[str]:
    """Avisos sobre la foto: movida/fuera de foco, oscura o de baja resolución.

    Borrosa = casi no pierde bordes al desenfocarla un poco más (una foto nítida
    pierde mucho). Se mide sobre la imagen sin ruido (filtro de mediana) para que
    el grano del celular no pase por nitidez.
    """
    if img is None:
        return []
    from PIL import ImageFilter, ImageStat
    avisos = []
    g = img.convert("L")
    g.thumbnail((1400, 1400))
    g = g.filter(ImageFilter.MedianFilter(3))
    bordes = ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).stddev[0]
    rebordes = ImageStat.Stat(
        g.filter(ImageFilter.GaussianBlur(1.5)).filter(ImageFilter.FIND_EDGES)).stddev[0]
    if bordes > 0 and rebordes / bordes >= _BORROSA:
        avisos.append("La foto está movida o fuera de foco: si algún dato no coincide "
                      "con el papel, sacá otra apoyando el celular y con más luz.")
    if ImageStat.Stat(g).mean[0] < _OSCURA:
        avisos.append("La foto está muy oscura: si algún dato no coincide, sacá otra con más luz.")
    if max(img.size) < _LADO_MIN:
        avisos.append("La foto es de baja resolución: acercá más el celular a la factura.")
    return avisos


def _mejorar(img):
    """Versión 'escaneada' de la foto para el reintento: saca sombras, arrugas y
    manchas grandes (restando el fondo), y oscurece el texto.

    Se calcula el fondo de cada zona (el papel, con su sombra) con un desenfoque
    grande y se le resta la foto: queda solo lo que es más oscuro que el papel
    alrededor, o sea, la tinta.
    """
    from PIL import ImageChops, ImageFilter, ImageOps
    g = img.convert("L").filter(ImageFilter.MedianFilter(3))
    radio = max(8, max(g.size) // 40)
    fondo = g.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(radio))
    plano = ImageOps.invert(ImageChops.subtract(fondo, g))
    plano = ImageOps.autocontrast(plano, cutoff=(1, 0))
    return plano.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=3))


def _guardar_mejorada(ruta: str) -> str | None:
    img = _abrir_imagen(ruta)
    if img is None:
        return None
    try:
        # nombre único: varias IAs pueden estar reintentando la misma foto a la vez
        destino = f"{os.path.splitext(ruta)[0]}-{uuid.uuid4().hex[:8]}-mejorada.png"
        _mejorar(img).save(destino)
        return destino
    except Exception:  # noqa: BLE001
        return None


def _prompt(insistir_items: bool) -> str:
    prompt = _PROMPT_VISION + _CUENTAS_HINT
    if insistir_items:
        prompt += ("\n\nIMPORTANTE: mirá con atención la TABLA DE DETALLE / RENGLONES "
                   "de la factura (columnas cantidad, descripción, precio, importe) y "
                   "cargá CADA fila en 'items'. No devuelvas 'items' vacío si hay renglones.")
    return prompt


def _json_de(txt: str, quien: str) -> dict:
    """El objeto JSON de la respuesta. Tolera texto alrededor, ```json``` y el
    razonamiento <think>…</think> de algunos modelos gratis (que puede traer
    llaves sueltas): se queda con el objeto más grande que se pueda leer."""
    txt = re.sub(r"<think>.*?</think>", "", txt or "", flags=re.S)
    dec = json.JSONDecoder()
    mejor = None
    for m in re.finditer(r"\{", txt):
        try:
            obj, fin = dec.raw_decode(txt, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and (mejor is None or fin - m.start() > mejor[0]):
            mejor = (fin - m.start(), obj)
    if mejor is None:
        raise ErrorOCR(f"{quien} no devolvió JSON")
    return _normalizar_vision(mejor[1])


def _con_items(c: dict) -> int:
    return sum(1 for it in (c.get("items") or [])
               if _num(str(it.get("precio_unitario", 0))) > 0)


def _lectura_dudosa(c: dict) -> bool:
    """La lectura parece incompleta o mal: conviene escalar al modelo siguiente."""
    if c.get("confianza", 0) < _GEMINI_ESCALA:
        return True
    tot = c.get("total") or 0
    if c.get("numero") and _con_items(c) == 0:
        return True                       # hay factura pero no sacó renglones con precio
    if 0 < tot < 5000:
        return True                       # ninguna factura real cuesta < 5.000 Gs
    suma = sum(i["cantidad"] * i["precio_unitario"] for i in (c.get("items") or []))
    if suma > 0 and tot > 0 and abs(suma - tot) > tot * 0.30:
        return True                       # los renglones no cuadran con el total
    return False


def _espera(limite: float | None) -> float:
    """Timeout de un pedido: el normal, recortado a lo que queda hasta `limite`."""
    if limite is None:
        return _GEMINI_TIMEOUT
    return max(5.0, min(_GEMINI_TIMEOUT, limite - time.monotonic()))


def _cascada(prov: str, modelos: list[str], claves: list[str], pedir, plazo: float,
             limite: float | None = None) -> dict:
    """Prueba los modelos de un proveedor en orden (del más rápido al más grande)
    hasta tener una lectura confiable.

    Por cada modelo se prueban las claves por turno: si una clave no tiene cupo
    (429) se pasa a la siguiente con el MISMO modelo, porque cada clave tiene su
    propio cupo. Lo que dio 429 queda en espera `_ENFRIA_429` s y se saltea sin
    llamar, así no se pierde tiempo golpeando un cupo agotado.
    """
    import urllib.error as _ue
    t_ini = time.monotonic()
    mejor, ult = None, None
    for mi, modelo in enumerate(modelos):
        if mi > 0 and time.monotonic() - t_ini > plazo:
            break                                    # sin tiempo para escalar
        if limite is not None and time.monotonic() > limite - 5:
            break                                    # se acabó el tiempo de la foto
        campos = None
        for clave in _en_turno(prov, claves):
            if limite is not None and time.monotonic() > limite - 5:
                break
            r_clave = f"{prov}|{_huella(clave)}"
            ranura = f"{r_clave}|{modelo}"
            if _enfriado(r_clave) or _enfriado(ranura):
                continue
            # Un reintento corto ante 500/503 solo en el primer modelo, y solo si
            # queda tiempo (el endpoint no puede colgarse).
            for intento in range(2 if mi == 0 else 1):
                try:
                    campos = (pedir(modelo, clave) if limite is None
                              else pedir(modelo, clave, timeout=_espera(limite)))
                    break
                except _ue.HTTPError as e:
                    ult = e
                    if e.code in (500, 502, 503) and intento == 0 and time.monotonic() - t_ini < 30:
                        time.sleep(3)
                        continue
                    if e.code == 429:
                        _enfriar(ranura, _ENFRIA_429)       # sin cupo: esta clave+modelo descansa
                        _contar(prov, "sin_cupo")
                    elif e.code in (401, 403):
                        _enfriar(r_clave, 600)              # clave inválida o sin permiso
                    elif e.code == 404:
                        _enfriar(ranura, 3600)              # el modelo ya no existe
                    elif e.code in (500, 502, 503, 504):
                        _enfriar(ranura, 20)
                    else:
                        raise ErrorOCR(f"{prov}: HTTP {e.code} "
                                       f"{e.read()[:120].decode(errors='replace')}") from e
                    break
                except Exception as e:  # noqa: BLE001 (timeout / red / JSON)
                    ult = e
                    break
            if campos is not None:
                break
            # otra clave solo sirve si el problema era de ESTA clave (cupo / permiso)
            if not (isinstance(ult, _ue.HTTPError) and ult.code in (429, 401, 403)):
                break
        if campos is None:
            continue
        campos["modelo_ia"] = modelo
        _contar(prov, "lecturas")
        # nos quedamos con el "menos dudoso"; entre dos igual de buenos, el de más ítems
        if mejor is None or (_lectura_dudosa(mejor) and not _lectura_dudosa(campos)) or (
                _lectura_dudosa(mejor) == _lectura_dudosa(campos)
                and _con_items(campos) > _con_items(mejor)):
            mejor = campos
        if not _lectura_dudosa(campos):
            return campos                          # lectura confiable: listo
        # dudosa -> se prueba el modelo siguiente
    if mejor is None:
        raise ErrorOCR(f"{prov}: {ult or 'sin cupo por ahora (todos sus modelos en espera)'}")
    if _lectura_dudosa(mejor):
        # ningún modelo quedó conforme: bajamos la confianza para que la interfaz
        # avise "revisá" y no muestre "100%" sobre datos que pueden estar mal
        mejor["confianza"] = min(mejor.get("confianza", 0), 0.55)
    return mejor


def _gemini_campos(ruta: str, insistir_items: bool = False, plazo: float = 55,
                   limite: float | None = None) -> dict:
    """Lee la factura con Google Gemini (REST, sin SDK)."""
    import urllib.request
    datos, media = _bytes_y_media(ruta)
    b64 = base64.standard_b64encode(datos).decode()
    cuerpo = {
        "contents": [{"parts": [
            {"inline_data": {"mime_type": media, "data": b64}},
            {"text": _prompt(insistir_items)},
        ]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
    }
    data = json.dumps(cuerpo).encode()
    modelos = [_GEMINI_MODELO] + [m for m in _GEMINI_FALLBACKS if m != _GEMINI_MODELO]

    def _pedir(modelo: str, clave: str, timeout: float = _GEMINI_TIMEOUT) -> dict:
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{modelo}:generateContent")
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Content-Type": "application/json", "User-Agent": _USER_AGENT,
            "x-goog-api-key": clave})
        resp = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
        return _json_de(resp["candidates"][0]["content"]["parts"][0]["text"], "Gemini")

    return _cascada("Gemini", modelos, _GEMINI_KEYS or ([_GEMINI_KEY] if _GEMINI_KEY else []),
                    _pedir, plazo, limite)


def _libre_campos(nombre: str, ruta: str, insistir_items: bool = False, plazo: float = 40,
                  limite: float | None = None) -> dict:
    """Lee la factura con una IA gratis compatible con la API de chat de OpenAI."""
    import urllib.request
    p = _LIBRES[nombre]
    datos, media = _bytes_y_media(ruta)
    if media == "application/pdf":
        raise ErrorOCR(f"{nombre} no lee PDF")
    b64 = base64.standard_b64encode(datos).decode()

    def _post(cuerpo: dict, clave: str, timeout: float) -> dict:
        req = urllib.request.Request(p["url"], data=json.dumps(cuerpo).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": _USER_AGENT,
                                              "Authorization": f"Bearer {clave}"})
        return json.loads(urllib.request.urlopen(req, timeout=timeout).read())

    def _pedir(modelo: str, clave: str, timeout: float = _GEMINI_TIMEOUT) -> dict:
        import urllib.error as _ue
        cuerpo = {
            "model": modelo, "temperature": 0, "max_tokens": 3000,
            # sin esto, varios modelos gratis contestan con texto alrededor o en
            # markdown y la lectura se perdía ("no devolvió JSON")
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:{media};base64,{b64}"}},
                {"type": "text", "text": _prompt(insistir_items)},
            ]}],
        }
        try:
            resp = _post(cuerpo, clave, timeout)
        except _ue.HTTPError as e:
            if e.code != 400:
                raise
            cuerpo.pop("response_format")            # el modelo no acepta el modo JSON
            resp = _post(cuerpo, clave, timeout)
        contenido = resp["choices"][0]["message"]["content"]
        if isinstance(contenido, list):          # algunos devuelven partes
            contenido = "".join(x.get("text", "") for x in contenido if isinstance(x, dict))
        try:
            campos = _json_de(contenido, nombre)
        except ErrorOCR:
            _sin_json(nombre, contenido)
            raise
        _SIN_JSON.pop(nombre, None)
        return campos

    return _cascada(nombre, p["modelos"], p["claves"], _pedir, plazo, limite)


# Un proveedor que una y otra vez contesta sin JSON (p. ej. un modelo gratis que
# cambió) solo hace perder tiempo: tras 3 seguidas se pausa 30 minutos.
_SIN_JSON: dict[str, int] = {}
_PAUSA_SIN_JSON = 1800


def _sin_json(nombre: str, contenido) -> None:
    with _CUPO_LOCK:
        _SIN_JSON[nombre] = _SIN_JSON.get(nombre, 0) + 1
        n = _SIN_JSON[nombre]
    _log(f"{nombre} contestó sin JSON ({n} seguidas): {str(contenido)[:150]!r}")
    if n >= 3:
        _SIN_JSON.pop(nombre, None)
        for k in (_LIBRES.get(nombre) or {}).get("claves", []):
            _enfriar(f"{nombre}|{_huella(k)}", _PAUSA_SIN_JSON)


def _moneda(v) -> str:
    """'PYG' para guaraníes (o si no se sabe); el código ISO si es extranjera."""
    t = str(v or "").strip().upper()
    if not t or "GUARA" in t or t in ("PYG", "GS", "GS.", "₲"):
        return "PYG"
    if "USD" in t or "DOLAR" in t or "DÓLAR" in t or "US$" in t or t == "U$S":
        return "USD"
    if "BRL" in t or "REAL" in t or "R$" in t:
        return "BRL"
    if "ARS" in t or "PESO" in t:
        return "ARS"
    if "EUR" in t or "EURO" in t:
        return "EUR"
    return "PYG"


def _num_decimal(s: str) -> float:
    """Importe en moneda extranjera de un KuDE: la coma es decimal ("8.005,14",
    "0,4455"); el punto, de miles, salvo que esté seguido de 1-2 o 4+ dígitos
    ("6388.65", "0.4455") y no forme grupos de 3."""
    s = s.strip().replace(" ", "").replace("US$", "").replace("USD", "").replace("$", "").strip(".-")
    if not s:
        return 0.0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif "." in s and re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _a_guaranies(campos: dict, moneda: str, tc: float) -> None:
    """Pasa a guaraníes, con el tipo de cambio de la factura, una factura en
    moneda extranjera (la contabilidad y el IVA se llevan en Gs.)."""
    total_ext = campos["total"]
    total = round(total_ext * tc)
    for _t, base, iva in _TASAS:
        bruto = campos[base] + campos[iva]
        campos[iva] = round(campos[iva] * tc)
        campos[base] = round(bruto * tc) - campos[iva] if bruto else 0
    campos["exento"] = round(campos["exento"] * tc)
    desg = sum(campos[k] for k in ("gravado_10", "iva_10", "gravado_5", "iva_5", "exento"))
    if total and desg and desg != total and abs(desg - total) <= 3:
        k = max(("gravado_10", "gravado_5", "exento"), key=lambda x: campos[x])
        campos[k] += total - desg           # diferencia de redondeo
    campos["total"] = total
    for it in campos["items"]:
        it["precio_unitario"] = round(it["precio_unitario"] * tc, 2)
    suma = sum(i["cantidad"] * i["precio_unitario"] for i in campos["items"])
    if total and suma and abs(suma - total) <= total * 0.02:
        for it in campos["items"]:
            it["precio_unitario"] = round(it["precio_unitario"] * total / suma, 4)
    campos["moneda"], campos["tipo_cambio"], campos["total_moneda"] = moneda, tc, total_ext
    campos.setdefault("revisar", []).append(
        f"Factura en {moneda} (total {total_ext:,.2f}) al tipo de cambio {tc:,.2f} de la "
        f"factura: los montos se pasaron a guaraníes (Gs. {total:,.0f}). Revisá el cambio."
        .replace(",", "X").replace(".", ",").replace("X", "."))


def _normalizar_vision(d: dict) -> dict:
    g = lambda k: d.get(k)
    moneda = _moneda(g("moneda"))
    tc = _num_decimal(str(g("tipo_cambio") or "")) if moneda != "PYG" else 0.0
    monto = _num_decimal if moneda != "PYG" else _num
    def n(k):
        v = d.get(k)
        return monto(str(v)) if v not in (None, "") else 0.0
    campos = {
        "ruc": None, "ruc_emisor": None, "ruc_receptor": None,
        "nombre_emisor": g("nombre_emisor"), "nombre_receptor": g("nombre_receptor"),
        "timbrado": (re.sub(r"\D", "", str(g("timbrado"))) or None) if g("timbrado") else None,
        "numero": (re.sub(r"\s", "", str(g("numero"))) or None) if g("numero") else None,
        "fecha": None, "condicion": None,
        "gravado_10": n("gravado_10"), "iva_10": n("iva_10"),
        "gravado_5": n("gravado_5"), "iva_5": n("iva_5"),
        "exento": n("exento"), "total": n("total"),
        "rubro": (str(g("rubro")).strip().lower() or None) if g("rubro") else None,
        "cuenta_sugerida": None,
        "items": [], "confianza": 0.0,
    }
    cs = str(g("cuenta_sugerida") or "").strip()
    if cs and (not _CUENTAS_CODIGOS or cs in _CUENTAS_CODIGOS):
        campos["cuenta_sugerida"] = cs
    for k in ("ruc_emisor", "ruc_receptor"):
        v = g(k)
        if v:
            campos[k] = re.sub(r"\s", "", str(v))
    campos["ruc"] = campos["ruc_emisor"]
    if g("cdc"):
        mc = re.search(r"\d{44}", re.sub(r"[\s.\-]", "", str(g("cdc"))))
        if mc:
            campos["cdc"] = mc.group(0)
    f = g("fecha")
    if f:
        mi = re.search(r"(20\d{2})-(\d{1,2})-(\d{1,2})", str(f)) or re.search(
            r"(\d{1,2})[/\-.](\d{1,2})[/\-.](20\d{2})", str(f))
        if mi:
            a, b, c = mi.groups()
            y, mo, d_ = (a, b, c) if len(a) == 4 else (c, b, a)
            try:
                campos["fecha"] = date(int(y), int(mo), int(d_)).isoformat()
            except ValueError:
                pass
    cond = str(g("condicion") or "").upper()
    if "CRÉD" in cond or "CRED" in cond:
        campos["condicion"] = "CREDITO"
    elif "CONT" in cond:
        campos["condicion"] = "CONTADO"
    for it in (g("items") or []):
        if not isinstance(it, dict):
            continue
        desc = str(it.get("descripcion") or "").strip()
        cant = _num(str(it.get("cantidad", 1))) or 1
        pu = monto(str(it.get("precio_unitario", 0)))
        imp = monto(str(it.get("importe", 0)))
        # si vino el total del renglón pero no el unitario, lo derivo
        if pu <= 0 and imp > 0:
            pu = round(imp / cant, 2) if cant else imp
        if pu <= 0 and not desc:
            continue          # renglón vacío -> descartar
        tasa = _num(str(it.get("iva_tasa", 0.1)))
        tasa = 0.10 if tasa in (10, 0.1) else (0.05 if tasa in (5, 0.05) else (tasa if tasa in (0, 0.1, 0.05) else 0.10))
        campos["items"].append({
            "descripcion": (desc or "Ítem")[:120],
            "cantidad": cant,
            "precio_unitario": pu, "iva_tasa": tasa})
    # KuDE: si el modelo puso el "valor de venta" (que YA incluye IVA) como
    # gravado, se corrige a neto = bruto - IVA de esa tasa.
    for base, iva, tasa in (("gravado_10", "iva_10", 0.10), ("gravado_5", "iva_5", 0.05)):
        b, i = campos[base], campos[iva]
        if b > 0 and i > 0 and abs((b - b / (1 + tasa)) - i) <= i * 0.03:
            campos[base] = round(b - i, 2)      # b era bruto (valor de venta) de esa tasa

    # --- reconciliación aritmética ---
    # Tres fuentes del monto: el total, la suma del desglose (gravado+iva), y la
    # suma de los renglones. La que NO coincide con las otras dos probablemente
    # está mal leída (típico: un cero de más o de menos en el total manuscrito).
    suma_it = sum(i["cantidad"] * i["precio_unitario"] for i in campos["items"])
    desg = sum(campos[k] for k in ("gravado_10", "iva_10", "gravado_5", "iva_5", "exento"))
    tot = campos["total"]

    def _parecidos(a, b):
        return a > 0 and b > 0 and abs(a - b) <= max(a, b) * 0.05

    def _mismo_orden(a, b):
        """b es a con un cero de más/menos (o dos, o tres): devuelve el b corregido."""
        for k in (10, 100, 1000, 0.1, 0.01, 0.001):
            if _parecidos(a * k, b):
                return a * k
        return None

    # Solo se "corrige" cuando hay una explicación limpia (un cero de más/menos,
    # o falta una de las tres fuentes). Si dos fuentes presentes se contradicen
    # sin que un simple factor de 10 las reconcilie, NO se adivina cuál tiene
    # razón: se deja tal cual y se marca dudoso -> confianza baja, que el modelo
    # grande reintente y, si tampoco resuelve, que lo revise una persona.
    dudoso = False
    if desg and suma_it:
        ref = desg if _parecidos(desg, suma_it) else max(desg, suma_it)
        if not _parecidos(desg, suma_it):
            dudoso = True          # el desglose y los renglones no coinciden entre sí
    else:
        ref = desg or suma_it

    if ref > 0:
        if not tot:
            campos["total"] = tot = round(ref, 2)          # única fuente firme: se toma
        elif not _parecidos(tot, ref):
            corr = _mismo_orden(tot, ref)
            if corr:
                campos["total"] = tot = round(corr, 2)     # cero de más/menos: corrección limpia
            else:
                dudoso = True       # no cuadra y no es un problema de ceros: no se toca
    elif tot and not desg:
        # solo tenemos el total: el desglose sale de las tasas de los renglones o,
        # sin renglones, se supone 10% y se pide revisar (ver _desglose_desde_total)
        _desglose_desde_total(campos, tot)

    if not dudoso:
        # si el total quedó firme y hay renglones, escalarlos para que cuadren exacto
        if campos["items"] and suma_it > 0 and tot and abs(suma_it - tot) <= tot * 0.15:
            factor = tot / suma_it
            for i in campos["items"]:
                i["precio_unitario"] = round(i["precio_unitario"] * factor, 2)
        # si el desglose no cuadra con el total firme, recalcularlo desde el total
        desg = sum(campos[k] for k in ("gravado_10", "iva_10", "gravado_5", "iva_5", "exento"))
        if tot and (not desg or abs(desg - tot) > tot * 0.02):
            _desglose_desde_total(campos, tot)

    if moneda != "PYG":
        if tc > 1:
            _a_guaranies(campos, moneda, tc)
        else:
            dudoso = True
            campos.setdefault("revisar", []).append(
                f"La factura es en {moneda} y no se leyó el tipo de cambio: pasá los "
                "montos a guaraníes a mano.")
    conf = d.get("confianza")
    try:
        conf = float(conf)
    except (TypeError, ValueError):
        conf = 0.0
    llenos = sum(1 for k in ("ruc_emisor", "timbrado", "numero", "fecha", "total") if campos.get(k))
    campos["confianza"] = round(min(conf, 0.4) if dudoso
                                else (max(conf, llenos / 5) if campos["total"] else min(conf, 0.4)), 2)
    campos["monto_dudoso"] = dudoso
    return _controles(campos)


_TASAS = ((0.10, "gravado_10", "iva_10"), (0.05, "gravado_5", "iva_5"))


def _desglose_desde_total(campos: dict, total: float) -> None:
    """Rearma gravado/IVA/exento para que sumen `total` SIN cambiar de tasa.

    Las proporciones salen del desglose leído (si lo hay) o de las tasas de los
    renglones. Solo si no hay ninguna de las dos se supone 10%, y se avisa: cargar
    al 10% una factura al 5% (supermercado, farmacia) duplica el crédito fiscal.
    """
    brutos = {t: campos.get(b, 0) + campos.get(i, 0) for t, b, i in _TASAS}
    brutos[0] = campos.get("exento", 0)
    origen = "desglose"
    if sum(brutos.values()) <= 0:
        origen = "items"
        brutos = {0.10: 0.0, 0.05: 0.0, 0: 0.0}
        for it in campos.get("items") or []:
            brutos[it.get("iva_tasa", 0.10)] = (brutos.get(it.get("iva_tasa", 0.10), 0)
                                                + it["cantidad"] * it["precio_unitario"])
    suma = sum(brutos.values())
    if suma <= 0:
        origen, brutos, suma = "supuesto", {0.10: total, 0.05: 0.0, 0: 0.0}, total
    elif origen == "desglose":
        campos.setdefault("revisar", []).append(
            "El desglose de IVA no cuadraba con el total: se ajustó respetando las tasas leídas.")
    if origen == "supuesto":
        campos.setdefault("revisar", []).append(
            "No se leyó el desglose de IVA: se supuso todo al 10%. Si la factura es al 5% "
            "o tiene exentas, corregilo.")
    factor = total / suma
    for t, b, i in _TASAS:
        bruto = round(brutos.get(t, 0) * factor, 2)
        campos[b] = round(bruto / (1 + t), 2) if bruto else 0.0
        campos[i] = round(bruto - campos[b], 2) if bruto else 0.0
    campos["exento"] = round(total - sum(campos[k] for _, b, i in _TASAS for k in (b, i)), 2)
    if abs(campos["exento"]) < 1:
        campos["exento"] = 0.0


def _controles(campos: dict) -> dict:
    """Chequeos que no dependen del modelo: DV del RUC, DV del CDC y fecha.

    No corrigen nada (un DV mal puede ser un dígito mal leído en el número):
    agregan un aviso en `revisar` y bajan la confianza para que no figure 100%.
    """
    from .ruc import digito_verificador, normalizar
    avisos = campos.setdefault("revisar", [])
    for k, quien in (("ruc_emisor", "del emisor"), ("ruc_receptor", "del cliente")):
        v = campos.get(k)
        if not v or "-" not in str(v):
            continue
        try:
            num, dv = normalizar(v)
            esperado = digito_verificador(num)
        except Exception:  # noqa: BLE001
            continue
        if dv != esperado:
            avisos.append(f"El RUC {quien} {v} no es válido (con ese número el dígito "
                          f"verificador sería {esperado}): revisá que esté bien leído.")
    cdc = campos.get("cdc")
    if cdc and digito_verificador(cdc[:43]) != int(cdc[43]):
        avisos.append("El CDC no es válido (dígito verificador): revisá que esté bien leído.")
    elif cdc:
        _datos_del_cdc(campos, cdc, avisos)
    if campos.get("fecha") and campos["fecha"] > date.today().isoformat():
        avisos.append(f"La fecha {campos['fecha']} es futura: probablemente se leyó mal.")
    if avisos:
        campos["confianza"] = min(campos.get("confianza", 0), 0.8)
    return campos


def _ruc_valido(v) -> bool:
    from .ruc import digito_verificador, normalizar
    try:
        num, dv = normalizar(v)
        return dv == digito_verificador(num)
    except Exception:  # noqa: BLE001
        return False


def _datos_del_cdc(campos: dict, cdc: str, avisos: list) -> None:
    """El CDC (44 dígitos, con DV válido) trae el número de factura, el RUC del
    emisor y la fecha de emisión: son más confiables que lo leído en la foto
    (que puede tomar, p. ej., el número de una remisión asociada)."""
    del_cdc = {
        "numero": f"{cdc[11:14]}-{cdc[14:17]}-{cdc[17:24]}",
        "ruc_emisor": f"{int(cdc[2:10])}-{cdc[10]}",
        "fecha": f"{cdc[25:29]}-{cdc[29:31]}-{cdc[31:33]}",
    }
    try:
        date.fromisoformat(del_cdc["fecha"])
    except ValueError:
        del del_cdc["fecha"]
    nombres = {"numero": "número de factura", "ruc_emisor": "RUC del emisor", "fecha": "fecha"}
    for k, v in del_cdc.items():
        leido = campos.get(k)
        if leido == v:
            continue
        if k == "ruc_emisor" and leido:
            if re.sub(r"\D", "", str(leido)) == re.sub(r"\D", "", v):
                continue
            if _ruc_valido(leido):
                # dos RUC válidos que no coinciden: no se adivina cuál está bien
                avisos.append(f"El RUC del emisor leído ({leido}) no coincide con el del "
                              f"CDC ({v}): revisá cuál es el correcto.")
                continue
        if leido:
            avisos.append(f"El {nombres[k]} leído ({leido}) no coincide con el CDC: "
                          f"se tomó el del CDC ({v}).")
        campos[k] = v
        if k == "ruc_emisor":
            campos["ruc"] = v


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
    import time as _t
    t_ini = _t.monotonic()
    avisos_foto = calidad_imagen(_abrir_imagen(ruta))
    r = _extraer(ruta, t_ini)
    if avisos_foto:
        c = r["campos"]
        c["revisar"] = avisos_foto + [a for a in (c.get("revisar") or []) if a not in avisos_foto]
        c["confianza"] = min(c.get("confianza", 0), 0.8)
    return r


def _mejor_lectura(a: dict, b: dict) -> dict:
    """Entre dos lecturas de la misma factura, la más confiable."""
    def puntaje(c):
        return (not c.get("monto_dudoso"), c.get("confianza", 0),
                len(c.get("items") or []))
    return b if puntaje(b) > puntaje(a) else a


def _con_reintento(fn, ruta: str, t_ini: float, **kw) -> dict:
    """Lee con `fn`; si la lectura sale dudosa y es una foto, la vuelve a leer con
    la versión mejorada (sin sombras ni arrugas) y se queda con la mejor.
    Solo si queda tiempo: el endpoint tiene que responder antes de ~100 s."""
    import time as _t
    if fn is _gemini_campos or isinstance(fn, functools.partial):
        kw.setdefault("limite", t_ini + _PLAZO_GRATIS)   # tope de toda la foto
    campos = fn(ruta, insistir_items=True, **kw)
    if campos.get("confianza", 0) >= _GEMINI_ESCALA and not campos.get("monto_dudoso"):
        return campos
    if _t.monotonic() - t_ini > 40:
        return campos
    mejorada = _guardar_mejorada(ruta)
    if not mejorada:
        return campos
    try:
        if fn is _gemini_campos or isinstance(fn, functools.partial):
            kw["plazo"] = 15                 # solo el primer modelo o dos
        otra = fn(mejorada, insistir_items=True, **kw)
        elegida = _mejor_lectura(campos, otra)
        if elegida is otra:
            otra["foto_mejorada"] = True
        return elegida
    except Exception:  # noqa: BLE001 — la primera lectura sigue valiendo
        return campos
    finally:
        try:
            os.remove(mejorada)
        except OSError:
            pass


# Cómo trabajan juntas las IA gratis (parámetro ocr_consenso):
#   "dudosa"  (por defecto): lee UNA (la primera con cupo); solo si su lectura
#             sale dudosa, opinan hasta 2 más en paralelo y se vota. Cada foto
#             gasta cupo de una sola IA, así se SUMAN los cupos de todas y entran
#             más fotos por día.
#   "siempre": todas leen cada foto a la vez (más controles, pero cada foto
#             gasta cupo de todas: entran tantas fotos como permita la de menos cupo).
#   "nunca"  : la primera que responda, sin segunda opinión.
_CONSENSO = "dudosa"


def configurar_consenso(modo: str | None) -> None:
    global _CONSENSO
    _CONSENSO = modo if modo in ("dudosa", "siempre", "nunca") else "dudosa"


def _pide_segunda_opinion(c: dict) -> bool:
    return _lectura_dudosa(c) or bool(c.get("monto_dudoso")) or bool(c.get("revisar"))


# Tope para esperar a las IAs que leen en paralelo: el endpoint tiene que
# responder antes de que lo corte el proxy (~100 s). La que no llegó, no cuenta.
_PLAZO_IAS = float(os.environ.get("ARANDUKA_OCR_PLAZO", "75"))
# Presupuesto de tiempo de una foto (el proxy de Render corta a ~100 s):
#   las IA gratis, hasta _PLAZO_GRATIS s en total; Anthropic, a lo sumo
#   _TIMEOUT_PAGA s más; y Tesseract, lo que quede.
_PLAZO_GRATIS = float(os.environ.get("ARANDUKA_OCR_PLAZO_GRATIS", "50"))
# Hasta cuántos segundos la primera IA prueba modelos más grandes cuando duda,
# antes de dejar lugar a la segunda opinión de otra IA.
_PLAZO_ESCALAR = float(os.environ.get("ARANDUKA_OCR_PLAZO_ESCALAR", "15"))
_TIMEOUT_PAGA = float(os.environ.get("ARANDUKA_OCR_TIMEOUT_PAGA", "30"))


def _log(msg: str) -> None:
    try:
        print(f"[OCR] {msg}")
    except Exception:  # noqa: BLE001
        pass


def _leer_en_paralelo(tareas: list[tuple[str, object]], ruta: str, t_ini: float
                      ) -> tuple[list[tuple[str, dict]], Exception | None]:
    """Cada IA lee la misma foto a la vez. Devuelve [(nombre, campos)] de las que
    respondieron a tiempo, en el orden de `tareas`."""
    if not tareas:
        return [], None
    if len(tareas) == 1:                         # una sola: sin hilos
        nombre, fn = tareas[0]
        try:
            return [(nombre, _con_reintento(fn, ruta, t_ini))], None
        except Exception as e:  # noqa: BLE001
            _log(f"{nombre} falló: {type(e).__name__}: {str(e)[:300]}")
            return [], e
    from concurrent.futures import ThreadPoolExecutor, wait
    ex = ThreadPoolExecutor(max_workers=len(tareas), thread_name_prefix="ocr-ia")
    futuros = [(nombre, ex.submit(_con_reintento, fn, ruta, t_ini)) for nombre, fn in tareas]
    wait([f for _, f in futuros], timeout=max(5.0, _PLAZO_IAS - (time.monotonic() - t_ini)))
    # no esperar a las rezagadas: siguen solas y su resultado se descarta
    ex.shutdown(wait=False, cancel_futures=True)
    lecturas, err = [], None
    for nombre, f in futuros:
        if not f.done():
            _log(f"{nombre} no respondió a tiempo")
            continue
        e = f.exception()
        if e is not None:
            err = e
            _log(f"{nombre} falló: {type(e).__name__}: {str(e)[:300]}")
            continue
        lecturas.append((nombre, f.result()))
    return lecturas, err


# campos que se deciden por mayoría entre las IAs
_VOTO = ("ruc_emisor", "ruc_receptor", "timbrado", "numero", "fecha", "cdc",
         "condicion", "cuenta_sugerida", "rubro")
_NOMBRE_CAMPO = {"ruc_emisor": "el RUC del emisor", "ruc_receptor": "el RUC del cliente",
                 "timbrado": "el timbrado", "numero": "el número de factura",
                 "fecha": "la fecha", "cdc": "el CDC"}


def _norm_voto(v) -> str:
    s = re.sub(r"[^0-9A-Za-z]", "", str(v)).upper()
    return s.lstrip("0") or s


def _mismo_total(a: dict, b: dict) -> bool:
    ta, tb = a.get("total") or 0, b.get("total") or 0
    return ta > 0 and tb > 0 and abs(ta - tb) <= max(ta, tb) * 0.01


def _combinar(lecturas: list[tuple[str, dict]]) -> tuple[dict, str]:
    """Junta las lecturas de varias IAs de la MISMA factura en una sola.

    - Base: la lectura más sólida = sin montos contradictorios, que coincide en
      el total con más IAs, con más confianza y más renglones. Los importes y
      renglones salen enteros de esa lectura (mezclar montos de lecturas
      distintas rompería la aritmética que ya cuadró).
    - RUC, timbrado, número, fecha, CDC, condición, cuenta y rubro: por mayoría.
    - Si las IAs no coinciden y no hay mayoría, se avisa qué revisar.
    - Si dos o más coinciden en el total, la confianza sube (lo confirmaron
      lectores independientes); si ninguna coincide con otra, baja.
    """
    if len(lecturas) == 1:
        nombre, c = lecturas[0]
        return c, nombre

    def acuerdo(c):
        return sum(1 for _, o in lecturas if o is not c and _mismo_total(c, o))

    def puntaje(c):
        return (not c.get("monto_dudoso"), acuerdo(c), c.get("confianza", 0), _con_items(c),
                len(c.get("items") or []))

    nombre_base, base0 = max(lecturas, key=lambda x: puntaje(x[1]))
    base = copy.deepcopy(base0)
    # los avisos de RUC/CDC/fecha se recalculan sobre los valores votados
    base["revisar"] = [a for a in (base.get("revisar") or [])
                       if not a.startswith(("El RUC ", "El CDC ")) and "es futura" not in a]
    desacuerdos = []
    for k in _VOTO:
        votos: dict[str, list] = {}
        for _, c in lecturas:
            v = c.get(k)
            if v not in (None, ""):
                votos.setdefault(_norm_voto(v), []).append(v)
        if not votos:
            continue
        ganador = max(votos.values(), key=len)
        actual = votos.get(_norm_voto(base[k])) if base.get(k) else None
        if len(ganador) >= 2 and len(ganador) > len(actual or []):
            base[k] = ganador[0]
        total_votos = sum(len(x) for x in votos.values())
        if len(votos) > 1 and k in _NOMBRE_CAMPO and len(ganador) * 2 <= total_votos:
            opciones = " / ".join(str(x[0]) for x in votos.values())
            desacuerdos.append(f"Las IAs no coinciden en {_NOMBRE_CAMPO[k]} ({opciones}): "
                               "revisalo contra la factura.")
    base["ruc"] = base.get("ruc_emisor")

    n_acuerdo = acuerdo(base0)
    con_total = [c for _, c in lecturas if c.get("total")]
    if n_acuerdo == 0 and len(con_total) >= 2:
        tots = " / ".join(f"{c['total']:,.0f}".replace(",", ".") for c in con_total)
        desacuerdos.append(f"Las IAs leyeron totales distintos ({tots}): revisá el total.")
        base["confianza"] = min(base.get("confianza", 0), 0.55)
    elif n_acuerdo >= 1 and not base.get("monto_dudoso") and not base["revisar"]:
        # confirmado por lectores independientes
        base["confianza"] = round(max(base.get("confianza", 0), 0.9 if n_acuerdo == 1 else 0.95), 2)
    base["revisar"].extend(desacuerdos)
    _controles(base)
    base["revisar"] = list(dict.fromkeys(base["revisar"]))
    if base["revisar"]:
        base["confianza"] = min(base.get("confianza", 0), 0.8)
    base["ias"] = [{"motor": n, "modelo": c.get("modelo_ia"), "total": c.get("total"),
                    "confianza": c.get("confianza")} for n, c in lecturas]
    base["ias_coinciden"] = n_acuerdo + 1
    otros = [n for n, _ in lecturas if n != nombre_base]
    return base, f"{nombre_base} + {', '.join(otros)}"


def _extraer(ruta: str, t_ini: float) -> dict:
    err = None
    mejor = {"texto": "", "campos": parsear_texto(""), "motor": None}

    # 1) modelos de visión: la única vía que lee fotos de celular y manuscritas.
    #    Todas las gratis a la vez; Anthropic (pago) solo si no alcanzó.
    tareas: list[tuple[str, object]] = []
    hay_otras = bool(_LIBRES) and not ruta.lower().endswith(".pdf")
    if _GEMINI_KEY:
        # si hay otras IA, Gemini no escala por todos sus modelos cuando duda
        # (gastaba el tiempo de la foto): mejor que opine otra IA distinta
        tareas.append(("Gemini", functools.partial(_gemini_campos, plazo=_PLAZO_ESCALAR)
                       if hay_otras and _CONSENSO != "siempre" else _gemini_campos))
    if not ruta.lower().endswith(".pdf"):
        tareas += [(n, functools.partial(_libre_campos, n)) for n in _LIBRES]
    if _CONSENSO == "siempre":
        lecturas, err = _leer_en_paralelo(tareas, ruta, t_ini)
    else:
        # una por vez hasta que alguna lea (la que no tiene cupo falla al instante)
        lecturas, err, resto = [], None, list(tareas)
        while resto and not lecturas and time.monotonic() - t_ini < _PLAZO_GRATIS - 8:
            una, e = _leer_en_paralelo([resto.pop(0)], ruta, t_ini)
            lecturas, err = una, e or err
        if (lecturas and resto and _CONSENSO == "dudosa"
                and _pide_segunda_opinion(lecturas[0][1])
                and time.monotonic() - t_ini < _PLAZO_GRATIS - 10):
            otras, e = _leer_en_paralelo(resto[:2], ruta, t_ini)
            lecturas += otras
            err = e or err
    combinado = _combinar(lecturas) if lecturas else None
    if _VISION_KEY and not paga_pausada() and (
            combinado is None or combinado[0].get("confianza", 0) < 0.5) and (
            time.monotonic() - t_ini < _PLAZO_GRATIS + 10):
        pagas, e2 = _leer_en_paralelo([("ExtractorVision", _vision_campos)], ruta, t_ini)
        err = e2 or err
        if pagas:
            lecturas += pagas
            combinado = _combinar(lecturas)
    if combinado:
        campos, motor = combinado
        _log(f"IAs={[n for n, _ in lecturas]} elegida={motor} "
             f"coinciden={campos.get('ias_coinciden', 1)} conf={campos.get('confianza')}")
        r = {"texto": "", "campos": campos, "motor": motor}
        if campos.get("confianza", 0) >= 0.5:
            return r
        if campos.get("total") and campos.get("numero"):
            # la IA leyó con dudas pero leyó: Tesseract lee peor (no entiende la
            # tabla ni las letras a mano) y antes la reemplazaba solo porque su
            # "confianza" cuenta campos encontrados. Se devuelve la de la IA y la
            # pantalla avisa que hay que revisarla.
            campos.setdefault("revisar", []).append(
                "La lectura tiene dudas: revisá el total y los renglones contra la factura.")
            campos["revisar"] = list(dict.fromkeys(campos["revisar"]))
            return r
        mejor = r

    # 2) OCR clásico (PDF con capa de texto / Tesseract)
    try:
        motores = _motores(ruta)
    except ErrorOCR:
        if mejor["motor"]:
            return mejor
        if tareas or _VISION_KEY:
            # hay IA configuradas pero ninguna pudo leer (casi siempre: sin cupo
            # por ahora). Decirlo así, no "no hay motor de lectura disponible".
            raise ErrorOCR(
                "Las IA de lectura no pudieron leer la foto en este momento (sin cupo "
                "o sin respuesta). Probá de nuevo en unos minutos o cargá la factura "
                f"a mano. Detalle: {str(err)[:160] if err else 'sin respuesta'}") from err
        raise
    corrio = False
    for ext in motores:
        try:
            txt = ext.texto(ruta)
        except Exception as e:  # noqa: BLE001
            err = e
            continue
        corrio = True
        campos = parsear_texto(txt)
        r = {"texto": txt, "campos": campos, "motor": type(ext).__name__}
        if campos.get("confianza", 0) >= 0.4:
            return r
        if mejor["motor"] is None or campos.get("confianza", 0) >= mejor["campos"].get("confianza", 0):
            mejor = r
    if mejor["motor"]:
        return mejor
    if corrio:
        # el motor corrió pero no sacó datos útiles: foto borrosa / mala calidad
        raise ErrorOCR("No se pudieron leer los datos de la foto (imagen borrosa, "
                       "de baja resolución o mal encuadrada). Cargá la factura a mano, "
                       "o activá la lectura con IA (variable ARANDUKA_OCR_API_KEY).")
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
        # el desglose no cierra: reconstruirlo desde el total respetando las tasas leídas
        _desglose_desde_total(campos, campos["total"])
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
    return _controles(campos)
