"""API REST del sistema contable (FastAPI).

Ejecutar:  uvicorn api.main:app --reload
Docs:      http://127.0.0.1:8000/docs
"""
from __future__ import annotations

import hmac
import os
import re
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import (HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse, Response)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from contabilidad import (conectar, inicializar, cuentas, asientos, reportes,
                          terceros, cartera, bancos, inventario, nomina, config,
                          dashboard, ruc, facturacion_electronica as fe,
                          integraciones as integ)
from contabilidad.asientos import Linea, ErrorAsiento
from contabilidad.cuentas import ErrorCuenta
from contabilidad.terceros import ErrorTercero
from contabilidad.cartera import ErrorCartera
from contabilidad.bancos import ErrorBanco
from contabilidad.inventario import ErrorInventario
from contabilidad.nomina import ErrorNomina
from contabilidad.facturacion_electronica import ErrorFE
from contabilidad.integraciones import ErrorIntegracion
from contabilidad import (seguridad, backups, cierre, libros_fiscales, liquidaciones,
                          centros, activos, facturas as facturas_mod, ocr as ocr_mod,
                          ratelimit)
from contabilidad.cierre import ErrorCierre
from contabilidad.liquidaciones import ErrorLiquidacion
from contabilidad.centros import ErrorCentro
from contabilidad.activos import ErrorActivo
from contabilidad.facturas import Item, ErrorFactura
from contabilidad import importar as importar_mod, notas as notas_mod, marangatu as mg_mod
from contabilidad import importaciones as importaciones_mod   # aduana (distinto de "importar", el CSV masivo)
from contabilidad.importar import ErrorImportacion
from contabilidad.notas import ErrorNota
from contabilidad.marangatu import ErrorMarangatu
from contabilidad.db import USUARIO_ACTUAL, EMPRESA_ACTUAL, ROL_ACTUAL, conectar_empresa
from contabilidad import empresas as empresas_mod
from contabilidad.empresas import ErrorEmpresa

_RAIZ = Path(__file__).resolve().parent.parent
try:
    VERSION = (_RAIZ / "VERSION").read_text(encoding="utf-8").strip()
except OSError:
    VERSION = "0"
WEB_DIR = _RAIZ / "web"
# "build" cambia en cada despliegue: lo fija el hosting (ARANDUKA_BUILD / RENDER_GIT_COMMIT /
# RAILWAY_GIT_COMMIT_SHA) o, si no, el mtime del index.html al arrancar.
def _build_id() -> str:
    for k in ("ARANDUKA_BUILD", "RENDER_GIT_COMMIT", "RAILWAY_GIT_COMMIT_SHA", "SOURCE_COMMIT"):
        v = os.environ.get(k, "").strip()
        if v and not v.startswith("${"):
            return v[:12]
    try:
        return str(int((WEB_DIR / "index.html").stat().st_mtime))
    except OSError:
        return VERSION


_BUILD = _build_id()

app = FastAPI(title="Aranduka · Sistema Contable", version=VERSION)

# --- Autorización: cada endpoint declara su permiso con Depends(Perm("...")) ---
# (antes: una tabla de regex en el middleware; ahora es explícito por ruta y un
#  chequeo al arrancar garantiza que ninguna ruta quede sin control.)
_PERMISOS_VALIDOS = set().union(*seguridad.ROLES.values()) | {"*", "lectura"}


def Perm(permiso: str):
    """Dependencia de FastAPI: exige `permiso` al rol del usuario del request.
    Uso:  @app.post("/x", dependencies=[Perm("asiento.crear")])"""
    if permiso not in _PERMISOS_VALIDOS:
        raise RuntimeError(f"Perm(): permiso desconocido '{permiso}'")

    def _dep(request: Request):
        if not hasattr(request.state, "usuario"):
            # el middleware no autenticó este pedido (ruta de _ABIERTAS): un
            # Perm() acá no puede tomarse como "seguridad desactivada"
            raise HTTPException(401, "Iniciá sesión para continuar.")
        usr = request.state.usuario
        if usr is None:                      # seguridad desactivada -> ADMIN implícito
            return
        if not seguridad.tiene_permiso(usr["rol"], permiso):
            raise HTTPException(
                403, f"El rol {usr['rol']} no tiene el permiso '{permiso}'")

    _dep._aranduka_perm = permiso            # marca para el chequeo de arranque
    return Depends(_dep)


def _ip_cliente(request: Request) -> str:
    """IP real del que llama, para los límites por IP.

    Los encabezados X-Forwarded-For / CF-Connecting-IP los puede inventar el
    propio cliente: mandando uno distinto en cada pedido se esquivaba el límite
    de intentos. Orden de confianza:
    1. CF-Connecting-IP: la pone Cloudflare (delante de Render) y pisa la del
       cliente. Donde no hay Cloudflare delante (Northflank, Docker propio) hay
       que apagarlo con ARANDUKA_CONFIAR_CF=0, porque ahí llega tal cual.
    2. ARANDUKA_PROXY_SALTOS=n: la n-ésima de X-Forwarded-For contando desde la
       derecha (la que agregó el último proxy propio).
    3. La conexión TCP. Nunca el primer X-Forwarded-For.
    Para ver qué llega en producción: GET /estudio/diagnostico-ip (solo ADMIN)."""
    if os.environ.get("ARANDUKA_CONFIAR_CF", "1").strip() != "0":
        cf = request.headers.get("cf-connecting-ip", "").strip()
        if cf:
            return cf
    xff = [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]
    saltos = os.environ.get("ARANDUKA_PROXY_SALTOS", "").strip()
    if xff and saltos.isdigit() and int(saltos) >= 1:
        return xff[-min(int(saltos), len(xff))]
    return request.client.host if request.client else "desconocida"


def LimiteIP(bucket: str, maximo: int, ventana_seg: float):
    """Dependencia de FastAPI: como máximo `maximo` solicitudes cada
    `ventana_seg` segundos por IP, para el endpoint que declare esta
    dependencia (todas comparten `bucket` entre sí, contadores en memoria del
    proceso — ver `contabilidad.ratelimit`)."""
    def _dep(request: Request):
        if not ratelimit.permitir(bucket, _ip_cliente(request), maximo, ventana_seg):
            raise HTTPException(429, "Demasiadas solicitudes. Esperá un momento y volvé a intentar.")
    return Depends(_dep)


_ABIERTAS = ("/ui", "/docs", "/openapi.json", "/redoc", "/auth/login", "/",
             "/favicon.ico", "/config/publico", "/version", "/salud",
             "/auth/necesita-setup", "/auth/setup", "/cron/avisos", "/cron/latido", "/cron/sifen")


_SIN_DB = ("/ui", "/version", "/docs", "/openapi.json", "/redoc", "/favicon.ico")

# Cache de slugs de empresa válidos (evita 1 consulta por request). TTL corto.
_SLUGS_CACHE: dict = {"t": 0.0, "set": frozenset()}


def _slug_valido(con, slug: str) -> bool:
    import time as _t
    if _t.monotonic() - _SLUGS_CACHE["t"] > 30:
        try:
            filas = con.execute("SELECT slug FROM empresa WHERE activa = 1").fetchall()
            _SLUGS_CACHE["set"] = frozenset(r[0] for r in filas)
            _SLUGS_CACHE["t"] = _t.monotonic()
        except Exception:
            return empresas_mod.existe(con, slug)
    if slug in _SLUGS_CACHE["set"]:
        return True
    # no está en la caché: puede ser una empresa recién creada (la caché dura
    # 30 s y antes la empresa nueva daba "Elegí una empresa" hasta que vencía)
    if con.execute("SELECT 1 FROM empresa WHERE slug = ? AND activa = 1", (slug,)).fetchone():
        _SLUGS_CACHE["t"] = 0.0
        return True
    return False


@app.middleware("http")
async def guardia_seguridad(request: Request, call_next):
    path = request.url.path
    # Rutas que nunca tocan la base de control en el middleware: no abrir conexión.
    # (las abiertas resuelven su propia empresa; las de auth usan db_control())
    if request.method == "OPTIONS" or path == "/" or any(
            path == p or path.startswith(p + "/") for p in _SIN_DB) or any(
            path == p or path.startswith(p + "/") for p in _ABIERTAS):
        return await call_next(request)

    con = conectar()               # base = control (usuarios del estudio + directorio de empresas)
    inicializar(con)
    tok_e = None
    try:
        # empresa activa del request (validada contra el directorio)
        slug = request.headers.get("x-empresa", "").strip()
        if slug and _slug_valido(con, slug):
            tok_e = EMPRESA_ACTUAL.set(slug)

        if not config.seguridad_activa(con):
            request.state.usuario = None      # sin seguridad: los Perm() dejan pasar
            return await call_next(request)

        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.lower().startswith("bearer ") else ""
        try:
            usr = seguridad.usuario_de_token(con, token)
        except seguridad.ErrorSeguridad as e:
            return JSONResponse({"detail": str(e)}, status_code=401)
        # el permiso fino lo chequea cada endpoint con Depends(Perm("..."))
        request.state.usuario = usr
        # cada usuario solo ve los clientes que tiene asignados (el ADMIN, todos).
        # las rutas del "plano de control" (auth, directorio de empresas, config,
        # usuarios) usan la base de control, no la de la empresa: no exigen acceso
        # al slug aunque venga en la cabecera (puede quedar uno viejo en el cliente).
        _control = ("/auth/", "/empresas", "/config/", "/usuarios", "/roles",
                    "/estudio/", "/honorarios", "/version")
        empresa_scoped = not any(path == p or path.startswith(p) for p in _control)
        if slug and empresa_scoped and not empresas_mod.puede_ver(
                con, slug, usr["usuario"], usr["rol"]):
            return JSONResponse(
                {"detail": "No tenés acceso a este cliente. Pedile al administrador que te asigne."},
                status_code=403)
        tok = USUARIO_ACTUAL.set(usr["usuario"])
        tok_r = ROL_ACTUAL.set(usr["rol"])
        try:
            return await call_next(request)
        finally:
            USUARIO_ACTUAL.reset(tok)
            ROL_ACTUAL.reset(tok_r)
    finally:
        if tok_e is not None:
            EMPRESA_ACTUAL.reset(tok_e)
        con.close()


# Content-Security-Policy de la interfaz: propio + Google Fonts, sin marcos.
# JS inline: SOLO el <script> de index.html, autorizado por su hash. Sin
# 'unsafe-inline', un texto inyectado en la página (nombre de proveedor,
# concepto...) no puede ejecutar código ni robar el token de la sesión.
_CSP_BASE = (
    "default-src 'self'; "
    "script-src 'self' {hashes}; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
)
_CSP_CACHE: dict = {"mtime": None, "csp": ""}


def _csp() -> str:
    """CSP con el hash de cada <script> inline de index.html (se recalcula si el archivo cambia)."""
    import base64
    import hashlib
    p = WEB_DIR / "index.html"
    try:
        mtime = p.stat().st_mtime
    except OSError:
        mtime = None
    if _CSP_CACHE["mtime"] != mtime or not _CSP_CACHE["csp"]:
        hashes = []
        if mtime is not None:
            html = p.read_text(encoding="utf-8")
            for js in re.findall(r"<script>(.*?)</script>", html, flags=re.S):
                h = base64.b64encode(hashlib.sha256(js.encode("utf-8")).digest()).decode()
                hashes.append(f"'sha256-{h}'")
        _CSP_CACHE.update(mtime=mtime, csp=_CSP_BASE.format(hashes=" ".join(hashes)))
    return _CSP_CACHE["csp"]


# Registrado DESPUÉS de guardia_seguridad para que envuelva también sus respuestas
# de error (401/403): así toda respuesta lleva las cabeceras de seguridad.
@app.middleware("http")
async def cabeceras_seguridad(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        resp.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    # /docs y /redoc cargan Swagger/ReDoc desde un CDN: sin la CSP estricta
    p = request.url.path
    if not (p.startswith("/docs") or p.startswith("/redoc")):
        resp.headers.setdefault("Content-Security-Policy", _csp())
    return resp


@app.get("/dashboard", dependencies=[Perm("lectura")])
def get_dashboard(hasta: Optional[str] = None):
    con = db()
    try:
        return dashboard.resumen(con, hasta)
    finally:
        con.close()


def db():
    """Conexión a la base de la EMPRESA activa. Si el estudio tiene empresas cargadas
    y el request no eligió ninguna (cabecera X-Empresa), es un error de uso."""
    slug = EMPRESA_ACTUAL.get()
    if slug:
        try:
            con = conectar_empresa(slug)
            inicializar(con)
            return con
        except HTTPException:
            raise
        except Exception as e:  # base de la empresa caída o eliminada
            raise HTTPException(409, "La empresa seleccionada ya no está disponible. "
                                     "Elegí otra o creá una nueva.") from e
    con = conectar()
    try:
        hay_empresas = con.execute("SELECT COUNT(*) FROM empresa").fetchone()[0]
    except Exception:
        hay_empresas = 0
    if hay_empresas:
        con.close()
        raise HTTPException(400, "Elegí una empresa para operar.")
    inicializar(con)
    # Modo un-solo-libro: la base de control sólo sirve de libro si tiene el
    # esquema contable. Si es una base de control de estudio (sin `movimiento`)
    # y no hay empresas, no hay nada para operar todavía.
    try:
        con.execute("SELECT 1 FROM movimiento LIMIT 1").fetchone()
    except Exception:
        con.close()
        raise HTTPException(400, "Creá una empresa para empezar a operar.")
    return con


def db_control():
    con = conectar()
    inicializar(con)
    return con


def _ficha_fiscal_actual() -> dict | None:
    """Ficha fiscal (regimen_iva/regimen_renta/RUC) de la empresa activa —
    vive en la base de control, así que hace falta abrirla aparte de `db()`
    (que da la base del cliente). Usada por los generadores del archivo de
    Marangatú para los flags IMPUTA AL IVA/IRE/IRP-RSP."""
    slug = EMPRESA_ACTUAL.get()
    if not slug:
        return None
    cc = db_control()
    try:
        e = empresas_mod.obtener(cc, slug)
        return dict(e) if e else None
    finally:
        cc.close()


# ---------- modelos ----------
class CuentaIn(BaseModel):
    codigo: str
    nombre: str
    naturaleza: str
    codigo_padre: Optional[str] = None
    imputable: bool = True
    codigo_py: Optional[str] = None


class CodigoPyIn(BaseModel):
    codigo_py: Optional[str] = None


class LineaIn(BaseModel):
    cuenta: str
    debe: float = 0.0
    haber: float = 0.0
    detalle: Optional[str] = None
    centro: Optional[str] = None


class AsientoIn(BaseModel):
    fecha: str = Field(..., examples=["2026-01-15"])
    concepto: str
    referencia: Optional[str] = None
    lineas: list[LineaIn]


# ---------- cuentas ----------
@app.get("/cuentas", dependencies=[Perm("lectura")])
def listar_cuentas():
    con = db()
    try:
        return [dict(r) for r in cuentas.listar(con)]
    finally:
        con.close()


@app.post("/cuentas", status_code=201, dependencies=[Perm("cuenta.crear")])
def crear_cuenta(c: CuentaIn):
    con = db()
    try:
        cuentas.crear(con, c.codigo, c.nombre, c.naturaleza, c.codigo_padre, c.imputable,
                      codigo_py=c.codigo_py)
        return dict(cuentas.obtener(con, c.codigo))
    except ErrorCuenta as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.put("/cuentas/{codigo}/codigo-py", dependencies=[Perm("cuenta.crear")])
def cambiar_codigo_py(codigo: str, c: CodigoPyIn, request: Request):
    usr = getattr(request.state, "usuario", None)
    con = db()
    try:
        cuentas.cambiar_codigo_py(con, codigo, c.codigo_py,
                                  usuario=usr["usuario"] if usr else "sistema")
        return dict(cuentas.obtener(con, codigo))
    except ErrorCuenta as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# ---------- asientos ----------
@app.get("/asientos", dependencies=[Perm("lectura")])
def listar_asientos(anio: Optional[int] = None, incluir_anulados: bool = True):
    con = db()
    try:
        return asientos.listar(con, anio, incluir_anulados)
    finally:
        con.close()


@app.get("/asientos/{asiento_id}", dependencies=[Perm("lectura")])
def ver_asiento(asiento_id: int):
    con = db()
    try:
        a = asientos.obtener(con, asiento_id)
        if a is None:
            raise HTTPException(404, "Asiento no encontrado")
        return a
    finally:
        con.close()


@app.post("/asientos", status_code=201, dependencies=[Perm("asiento.crear")])
def crear_asiento(a: AsientoIn):
    con = db()
    try:
        aid = asientos.registrar(
            con, a.fecha, a.concepto,
            [Linea(**l.model_dump()) for l in a.lineas],
            referencia=a.referencia,
        )
        return asientos.obtener(con, aid)
    except ErrorAsiento as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/asientos/{asiento_id}/anular", status_code=201, dependencies=[Perm("asiento.anular")])
def anular_asiento(asiento_id: int, fecha: Optional[str] = None):
    con = db()
    try:
        nid = asientos.anular(con, asiento_id, fecha)
        return asientos.obtener(con, nid)
    except ErrorAsiento as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.delete("/asientos/{asiento_id}", dependencies=[Perm("*")])
def eliminar_asiento_huerfano(asiento_id: int):
    """Borra un asiento suelto (sin factura/nota/cobro que lo apunte). ADMIN."""
    con = db()
    try:
        asientos.eliminar_huerfano(con, asiento_id)
        return {"ok": True}
    except ErrorAsiento as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# ---------- terceros y cartera ----------
class TerceroIn(BaseModel):
    tipo: str
    nombre: str = Field(min_length=1, max_length=200)
    nif: Optional[str] = Field(None, max_length=30)
    email: Optional[str] = Field(None, max_length=200)
    cuenta: Optional[str] = Field(None, max_length=20)
    dias_pago: int = Field(30, ge=0, le=3650)
    es_exterior: bool = False


class TerceroEditIn(BaseModel):
    nombre: Optional[str] = Field(None, min_length=1, max_length=200)
    nif: Optional[str] = Field(None, max_length=30)
    email: Optional[str] = Field(None, max_length=200)
    cuenta: Optional[str] = Field(None, max_length=20)
    dias_pago: Optional[int] = Field(None, ge=0, le=3650)
    es_exterior: Optional[bool] = None


class DocumentoIn(BaseModel):
    tercero_id: int
    numero: str
    fecha: str
    importe: float
    sentido: Optional[str] = None
    vencimiento: Optional[str] = None
    asiento_id: Optional[int] = None
    base: Optional[float] = None
    iva: Optional[float] = None
    cuenta_resultado: Optional[str] = None
    cuenta_iva: Optional[str] = None
    concepto: Optional[str] = None
    generar_asiento: bool = True


class AplicacionIn(BaseModel):
    importe: float
    fecha: str
    medio: Optional[str] = None
    asiento_id: Optional[int] = None
    nota: Optional[str] = None
    cuenta_tesoreria: Optional[str] = None
    generar_asiento: bool = True
    retencion_iva: float = 0.0
    retencion_renta: float = 0.0
    ret_numero: Optional[str] = None
    ret_timbrado: Optional[str] = None


@app.get("/terceros", dependencies=[Perm("lectura")])
def listar_terceros(tipo: Optional[str] = None):
    con = db()
    try:
        return terceros.listar(con, tipo)
    finally:
        con.close()


@app.post("/terceros", status_code=201, dependencies=[Perm("cartera.documento")])
def crear_tercero(t: TerceroIn):
    con = db()
    try:
        tid = terceros.crear(con, t.tipo, t.nombre, t.nif, t.email, t.cuenta, t.dias_pago,
                             es_exterior=t.es_exterior)
        return dict(terceros.obtener(con, tid))
    except ErrorTercero as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.put("/terceros/{tercero_id}", dependencies=[Perm("cartera.documento")])
def editar_tercero(tercero_id: int, t: TerceroEditIn):
    con = db()
    try:
        terceros.editar(con, tercero_id, **t.model_dump(exclude_unset=True),
                        usuario=USUARIO_ACTUAL.get() or "sistema")
        return dict(terceros.obtener(con, tercero_id))
    except ErrorTercero as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/terceros/{tercero_id}/estado-cuenta", dependencies=[Perm("lectura")])
def estado_cuenta_tercero(tercero_id: int):
    con = db()
    try:
        return terceros.estado_cuenta(con, tercero_id)
    except ErrorTercero as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.post("/documentos", status_code=201, dependencies=[Perm("cartera.documento")])
def crear_documento(d: DocumentoIn):
    con = db()
    try:
        did = cartera.registrar_documento(
            con, d.tercero_id, d.numero, d.fecha, d.importe,
            d.sentido, d.vencimiento, d.asiento_id,
            base=d.base, iva=d.iva, cuenta_resultado=d.cuenta_resultado,
            cuenta_iva=d.cuenta_iva, concepto=d.concepto,
            generar_asiento=d.generar_asiento,
        )
        doc = con.execute("SELECT * FROM documento WHERE id = ?", (did,)).fetchone()
        return dict(doc)
    except (ErrorCartera, ErrorTercero) as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/documentos/{documento_id}", dependencies=[Perm("lectura")])
def documento_detalle(documento_id: int):
    con = db()
    try:
        return cartera.detalle(con, documento_id)
    except ErrorCartera as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.post("/documentos/{documento_id}/aplicar", status_code=201, dependencies=[Perm("cartera.aplicar")])
def aplicar_documento(documento_id: int, a: AplicacionIn):
    con = db()
    try:
        aid = cartera.aplicar(con, documento_id, a.importe, a.fecha, a.medio,
                              a.asiento_id, a.nota, cuenta_tesoreria=a.cuenta_tesoreria,
                              retencion_iva=a.retencion_iva, retencion_renta=a.retencion_renta,
                              ret_numero=a.ret_numero, ret_timbrado=a.ret_timbrado,
                              generar_asiento=a.generar_asiento)
        return dict(con.execute("SELECT * FROM aplicacion WHERE id = ?", (aid,)).fetchone())
    except ErrorCartera as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/documentos/{documento_id}/anular", status_code=200, dependencies=[Perm("cartera.documento")])
def anular_documento(documento_id: int):
    con = db()
    try:
        cartera.anular_documento(con, documento_id)
        return {"ok": True}
    except ErrorCartera as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/aplicaciones/{aplicacion_id}/anular", status_code=200, dependencies=[Perm("cartera.aplicar")])
def anular_aplicacion(aplicacion_id: int):
    """Deshace un cobro/pago cargado por error (revierte su asiento y sus
    retenciones, y el documento vuelve a quedar pendiente)."""
    con = db()
    try:
        doc_id = cartera.anular_aplicacion(con, aplicacion_id)
        return {"ok": True, "documento_id": doc_id}
    except ErrorCartera as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/cartera/pendientes", dependencies=[Perm("lectura")])
def cartera_pendientes(sentido: Optional[str] = None, a_fecha: Optional[str] = None):
    con = db()
    try:
        return cartera.pendientes(con, sentido, a_fecha)
    finally:
        con.close()


@app.get("/cartera/vencidos", dependencies=[Perm("lectura")])
def cartera_vencidos(sentido: Optional[str] = None, a_fecha: Optional[str] = None,
                     dias_aviso: int = 0):
    con = db()
    try:
        return cartera.vencidos(con, sentido, a_fecha, dias_aviso)
    finally:
        con.close()


@app.get("/cartera/aging", dependencies=[Perm("lectura")])
def cartera_aging(sentido: str, a_fecha: Optional[str] = None):
    con = db()
    try:
        return cartera.aging(con, sentido, a_fecha)
    finally:
        con.close()


# ---------- retenciones (IVA / renta) ----------
from contabilidad import retenciones as ret_mod


class RetencionIn(BaseModel):
    sentido: str
    tercero_id: int
    fecha: str
    ret_iva: float = 0.0
    ret_renta: float = 0.0
    base: float = 0.0
    numero: Optional[str] = None
    timbrado: Optional[str] = None
    factura_id: Optional[int] = None
    documento_id: Optional[int] = None


@app.get("/retenciones", dependencies=[Perm("lectura")])
def retenciones_listar(sentido: Optional[str] = None, desde: Optional[str] = None,
                       hasta: Optional[str] = None, orden: str = "asc"):
    con = db()
    try:
        return ret_mod.listar(con, sentido=sentido, desde=desde, hasta=hasta, orden=orden)
    finally:
        con.close()


@app.get("/retenciones/libro/{periodo}", dependencies=[Perm("lectura")])
def retenciones_libro(periodo: str, sentido: str = "SUFRIDA"):
    con = db()
    try:
        return ret_mod.libro(con, periodo, sentido)
    finally:
        con.close()


@app.post("/retenciones", status_code=201, dependencies=[Perm("cartera.aplicar")])
def retenciones_crear(r: RetencionIn):
    con = db()
    try:
        ids = ret_mod.registrar(con, r.sentido, r.tercero_id, r.fecha,
                                ret_iva=r.ret_iva, ret_renta=r.ret_renta, base=r.base,
                                numero=r.numero, timbrado=r.timbrado,
                                factura_id=r.factura_id, documento_id=r.documento_id)
        return {"ids": ids}
    except (ret_mod.ErrorRetencion, asientos.ErrorAsiento) as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/retenciones/{retencion_id}/anular", status_code=200, dependencies=[Perm("cartera.aplicar")])
def retenciones_anular(retencion_id: int, fecha: Optional[str] = None):
    con = db()
    try:
        ret_mod.anular(con, retencion_id, fecha)
        return {"ok": True}
    except ret_mod.ErrorRetencion as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/retenciones/{retencion_id}/numerar", dependencies=[Perm("cartera.aplicar")])
def retenciones_numerar(retencion_id: int):
    con = db()
    try:
        r0 = con.execute("SELECT numero, timbrado, fecha, asiento_id FROM retencion WHERE id=?",
                         (retencion_id,)).fetchone()
        if r0 is None:
            raise HTTPException(404, "Retención no encontrada")
        hermanas = [x["id"] for x in con.execute(
            "SELECT id FROM retencion WHERE (numero IS ? AND asiento_id = ?) OR numero = ?",
            (r0["numero"], r0["asiento_id"], r0["numero"] or "\x00"))]
        num = ret_mod.numerar(con, hermanas or [retencion_id])
        return {"numero": num}
    finally:
        con.close()


@app.get("/retenciones/{ref}/comprobante", response_class=HTMLResponse, dependencies=[Perm("lectura")])
def retenciones_comprobante(ref: str):
    con = db()
    try:
        return HTMLResponse(ret_mod.comprobante_html(con, ref))
    except ret_mod.ErrorRetencion as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.get("/retenciones/{periodo}/archivo", response_class=PlainTextResponse, dependencies=[Perm("lectura")])
def retenciones_archivo(periodo: str, sentido: str = "PRACTICADA"):
    con = db()
    try:
        txt = ret_mod.archivo_marangatu(con, periodo, sentido)
        return PlainTextResponse(txt, media_type="text/plain",
                                 headers={"Content-Disposition": f'attachment; filename="retenciones_{periodo}.txt"'})
    finally:
        con.close()


# ---------- conciliación bancaria ----------
class CuentaBancariaIn(BaseModel):
    nombre: str
    cuenta: str
    iban: Optional[str] = None


class ReglaIn(BaseModel):
    patron: str
    cuenta: str
    cuenta_bancaria_id: Optional[int] = None
    signo: Optional[str] = None
    concepto_asiento: Optional[str] = None
    prioridad: int = 100


class ConciliarIn(BaseModel):
    movimiento_id: int
    nota: Optional[str] = None


@app.get("/bancos", dependencies=[Perm("lectura")])
def listar_bancos():
    con = db()
    try:
        return [dict(r) for r in con.execute("SELECT * FROM cuenta_bancaria ORDER BY id")]
    finally:
        con.close()


@app.post("/bancos", status_code=201, dependencies=[Perm("*")])
def crear_banco(c: CuentaBancariaIn):
    con = db()
    try:
        return {"id": bancos.crear_cuenta_bancaria(con, c.nombre, c.cuenta, c.iban)}
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


async def _leer_subida(archivo: UploadFile, max_mb: int) -> bytes:
    """Lee un archivo subido con tope: sin esto, un archivo de varios GB se
    cargaba entero en memoria y tumbaba el servidor."""
    datos = await archivo.read(max_mb * 1024 * 1024 + 1)
    if len(datos) > max_mb * 1024 * 1024:
        raise HTTPException(413, f"El archivo supera el máximo de {max_mb} MB")
    return datos


@app.post("/bancos/{cb_id}/importar", dependencies=[Perm("banco.conciliar")])
async def importar_extracto(cb_id: int, archivo: UploadFile = File(...),
                            delimiter: str = ";", decimal: str = ","):
    import tempfile
    data = await _leer_subida(archivo, 10)
    con = db()
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=".csv", delete=False) as tmp:
            tmp.write(data)
            ruta = tmp.name
        try:
            return bancos.importar_extracto_csv(con, cb_id, ruta,
                                                delimiter=delimiter, decimal=decimal)
        finally:
            os.unlink(ruta)
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/bancos/{cb_id}/importar-ofx", dependencies=[Perm("banco.conciliar")])
async def importar_extracto_ofx_ep(cb_id: int, archivo: UploadFile = File(...)):
    import tempfile
    data = await _leer_subida(archivo, 10)
    con = db()
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=".ofx", delete=False) as tmp:
            tmp.write(data)
            ruta = tmp.name
        try:
            return bancos.importar_extracto_ofx(con, cb_id, ruta)
        finally:
            os.unlink(ruta)
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/bancos/{cb_id}/sugerencias", dependencies=[Perm("lectura")])
def banco_sugerencias(cb_id: int, dias: int = 4):
    con = db()
    try:
        return bancos.sugerencias(con, cb_id, dias)
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/bancos/{cb_id}/conciliar-automatico", dependencies=[Perm("banco.conciliar")])
def banco_conciliar_auto(cb_id: int, dias: int = 4):
    con = db()
    try:
        return bancos.conciliar_automatico(con, cb_id, dias)
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/movimientos-banco/{mb_id}/conciliar", status_code=201, dependencies=[Perm("banco.conciliar")])
def banco_conciliar_manual(mb_id: int, c: ConciliarIn):
    con = db()
    try:
        return {"id": bancos.conciliar_manual(con, mb_id, c.movimiento_id, nota=c.nota)}
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/movimientos-banco/{mb_id}/deshacer", dependencies=[Perm("banco.conciliar")])
def banco_deshacer(mb_id: int):
    con = db()
    try:
        bancos.deshacer_conciliacion(con, mb_id)
        return {"ok": True}
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/bancos/reglas", status_code=201, dependencies=[Perm("banco.regla")])
def crear_regla(r: ReglaIn):
    con = db()
    try:
        return {"id": bancos.crear_regla(con, r.patron, r.cuenta,
                                         cuenta_bancaria_id=r.cuenta_bancaria_id,
                                         signo=r.signo, concepto_asiento=r.concepto_asiento,
                                         prioridad=r.prioridad)}
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/bancos/{cb_id}/aplicar-reglas", dependencies=[Perm("banco.conciliar")])
def banco_aplicar_reglas(cb_id: int):
    con = db()
    try:
        return bancos.aplicar_reglas(con, cb_id)
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/bancos/{cb_id}/conciliacion", dependencies=[Perm("lectura")])
def banco_estado_conciliacion(cb_id: int, hasta: Optional[str] = None):
    con = db()
    try:
        return bancos.estado_conciliacion(con, cb_id, hasta)
    except ErrorBanco as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# ---------- inventario ----------
class ProductoIn(BaseModel):
    sku: str
    nombre: str
    metodo: str = "PROMEDIO"
    cuenta_existencias: str = "3000"
    cuenta_coste: str = "6100"
    cuenta_ventas: str = "7000"
    stock_minimo: float = 0


class EntradaIn(BaseModel):
    fecha: str
    cantidad: float
    coste_unitario: float
    concepto: Optional[str] = None
    referencia: Optional[str] = None
    contrapartida: str = "4000"
    generar_asiento: bool = True


class SalidaIn(BaseModel):
    fecha: str
    cantidad: float
    concepto: Optional[str] = None
    referencia: Optional[str] = None
    generar_asiento: bool = True


class AjusteIn(BaseModel):
    fecha: str
    cantidad_contada: float
    coste_unitario: Optional[float] = None
    concepto: Optional[str] = None


@app.get("/productos", dependencies=[Perm("lectura")])
def listar_productos():
    con = db()
    try:
        return [dict(r) for r in con.execute("SELECT * FROM producto ORDER BY sku")]
    finally:
        con.close()


@app.post("/productos", status_code=201, dependencies=[Perm("inventario.entrada")])
def crear_producto(p: ProductoIn):
    con = db()
    try:
        pid = inventario.crear_producto(con, p.sku, p.nombre, p.metodo,
                                        cuenta_existencias=p.cuenta_existencias,
                                        cuenta_coste=p.cuenta_coste, cuenta_ventas=p.cuenta_ventas,
                                        stock_minimo=p.stock_minimo)
        return dict(inventario.obtener(con, pid))
    except ErrorInventario as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/productos/{pid}/entrada", status_code=201, dependencies=[Perm("inventario.entrada")])
def producto_entrada(pid: int, e: EntradaIn):
    con = db()
    try:
        mid = inventario.entrada(con, pid, e.fecha, e.cantidad, e.coste_unitario,
                                 concepto=e.concepto, referencia=e.referencia,
                                 contrapartida=e.contrapartida, generar_asiento=e.generar_asiento)
        return dict(con.execute("SELECT * FROM movimiento_stock WHERE id = ?", (mid,)).fetchone())
    except ErrorInventario as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.post("/productos/{pid}/salida", status_code=201, dependencies=[Perm("inventario.entrada")])
def producto_salida(pid: int, s: SalidaIn):
    con = db()
    try:
        mid = inventario.salida(con, pid, s.fecha, s.cantidad, concepto=s.concepto,
                                referencia=s.referencia, generar_asiento=s.generar_asiento)
        return dict(con.execute("SELECT * FROM movimiento_stock WHERE id = ?", (mid,)).fetchone())
    except ErrorInventario as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.post("/productos/{pid}/ajuste", status_code=201, dependencies=[Perm("inventario.entrada")])
def producto_ajuste(pid: int, a: AjusteIn):
    con = db()
    try:
        mid = inventario.ajuste(con, pid, a.fecha, a.cantidad_contada,
                                coste_unitario=a.coste_unitario, concepto=a.concepto)
        return {"movimiento_id": mid, "sin_cambios": mid is None}
    except ErrorInventario as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.get("/productos/{pid}/kardex", dependencies=[Perm("lectura")])
def producto_kardex(pid: int, desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return inventario.kardex(con, pid, desde, hasta)
    except ErrorInventario as ex:
        raise HTTPException(404, str(ex))
    finally:
        con.close()


@app.get("/inventario/valoracion", dependencies=[Perm("lectura")])
def inventario_valoracion(a_fecha: Optional[str] = None):
    con = db()
    try:
        return inventario.valoracion(con, a_fecha=a_fecha)
    finally:
        con.close()


@app.get("/inventario/bajo-minimo", dependencies=[Perm("lectura")])
def inventario_bajo_minimo():
    con = db()
    try:
        return inventario.bajo_minimo(con)
    finally:
        con.close()


@app.get("/inventario/cuadre", dependencies=[Perm("lectura")])
def inventario_cuadre(cuenta_existencias: str = "3000", a_fecha: Optional[str] = None):
    con = db()
    try:
        return inventario.cuadre_contable(con, cuenta_existencias, a_fecha)
    finally:
        con.close()


# ---------- configuración ----------
_PARAMS_PUBLICOS = ("pais", "moneda", "moneda_simbolo", "moneda_decimales",
                    "moneda_sep_miles", "seguridad_activa", "fe_ambiente",
                    "fe_razon_social", "es_agente_retencion", "py_ret_iva_tasa",
                    "py_ret_renta_tasa", "fe_ruc", "fe_timbrado")
# fe_csc NO va acá: /config/publico responde sin login, y el CSC es el código
# con el que la SET valida el QR de las facturas electrónicas del cliente.
# Claves que /parametros no devuelve nunca, y las que solo ve quien puede editarlas.
_PARAMS_SECRETOS = ("smtp_pass",)
_PARAMS_SOLO_EDITOR = ("fe_csc",)
# Parámetros del servidor (correo, consulta de RUC, seguridad): solo ADMIN. Con
# parametro.editar un CONTADOR podía redirigir los avisos por correo o la URL
# de consulta de RUC a un servidor suyo.
_PARAMS_SOLO_ADMIN = ("seguridad_", "smtp_", "avisos_", "ruc_lookup_", "salud_", "ocr_")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Ícono de la pestaña (antes 404 en cada carga de página)."""
    datos = (_RAIZ / "contabilidad" / "assets" / "aranduka-logo.png").read_bytes()
    return Response(datos, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/version")
def version():
    """Versión y 'build' actuales. La interfaz web lo consulta para avisar de una actualización."""
    return {"version": VERSION, "build": _BUILD}


@app.get("/estudio/diagnostico-ocr", dependencies=[Perm("*")])
def salud_ocr(probar: bool = False):
    """Diagnóstico: qué motores de lectura de facturas están disponibles."""
    out = {}
    try:
        import pytesseract
        out["tesseract"] = str(pytesseract.get_tesseract_version())
        try:
            out["idiomas"] = sorted(pytesseract.get_languages(config=""))
        except Exception as e:
            out["idiomas"] = f"? — {e}"
    except Exception as e:
        out["tesseract"] = f"NO — {e}"
    try:
        import pypdf  # noqa: F401
        out["pypdf"] = "ok"
    except Exception as e:
        out["pypdf"] = f"NO — {e}"
    try:
        import pdf2image
        out["pdf2image"] = "ok" if pdf2image else "?"
    except Exception as e:
        out["pdf2image"] = f"NO — {e}"
    try:
        import anthropic  # noqa: F401
        out["anthropic_sdk"] = "ok"
    except Exception as e:
        out["anthropic_sdk"] = f"NO — {e}"
    out["api_key_vision_anthropic"] = bool(os.environ.get("ARANDUKA_OCR_API_KEY") or os.environ.get("ANTHROPIC_API_KEY"))
    out["api_key_gemini"] = bool(ocr_mod.claves_del_entorno(("ARANDUKA_GEMINI_API_KEY", "GEMINI_API_KEY")))
    # IAs en equipo: cuántas claves/modelos tiene cada una y cuántos están sin cupo ahora
    try:
        from contabilidad import ocr as _ocr
        _ocr.configurar_gemini(_ocr.claves_del_entorno(("ARANDUKA_GEMINI_API_KEY", "GEMINI_API_KEY")))
        _ocr.configurar_libres(True)
        out["ias_ocr"] = _ocr.estado_ias()
        out["uso_ias"] = _ocr.uso_ias()
        if probar:
            # pide la lista de modelos con cada clave: dice cuál anda y cuál no
            _ocr.configurar_vision(os.environ.get("ARANDUKA_OCR_API_KEY") or os.environ.get("ANTHROPIC_API_KEY") or "",
                                   None, os.environ.get("ARANDUKA_OCR_WORKSPACE", ""))
            out["prueba_claves"] = _ocr.probar_claves()
    except Exception as e:  # noqa: BLE001
        out["ias_ocr"] = f"NO — {e}"
    out["ocr_fotos_cada_5_min_por_ip"] = _OCR_POR_5MIN
    return out


@app.get("/config/publico")
def config_publico(x_empresa: str = Header("")):
    from contabilidad.db import motor
    ctrl = db_control()
    try:
        slug = x_empresa.strip() or None
        if slug and not empresas_mod.existe(ctrl, slug):
            slug = None
        cfg_con = conectar_empresa(slug) if slug else ctrl
        try:
            if slug:
                inicializar(cfg_con)
            datos = config.get_muchos(cfg_con, _PARAMS_PUBLICOS)   # 1 sola consulta
        finally:
            if slug:
                cfg_con.close()
        seg = config.seguridad_activa(ctrl)
        n_users = seguridad.contar_usuarios(ctrl)
        n_emp = ctrl.execute("SELECT COUNT(*) FROM empresa").fetchone()[0]
        datos["seguridad_activa"] = "1" if seg else "0"
        datos["motor_bd"] = motor()
        datos["necesita_setup"] = seg and n_users == 0
        datos["setup_pide_codigo"] = bool(_codigo_setup())
        datos["multiempresa"] = True
        datos["hay_empresas"] = n_emp > 0
        datos["empresa_actual"] = slug
        if slug:
            e = empresas_mod.obtener(ctrl, slug)
            if e:
                datos["tipo_persona"] = e["tipo_persona"]
                datos["regimen_renta"] = e["regimen_renta"]
        return datos
    finally:
        ctrl.close()


# ---------- empresas (clientes del estudio) ----------
class _FichaFiscalIn(BaseModel):
    es_agente_retencion: Optional[bool] = None
    es_agente_percepcion: Optional[bool] = None
    es_agente_informacion: Optional[bool] = None
    tiene_empleados: Optional[bool] = None
    exenta_anticipo_ire: Optional[bool] = None
    inicio_actividades: Optional[str] = None
    obligaciones_ruc: Optional[str] = None
    ips_zona: Optional[str] = None


class EmpresaIn(_FichaFiscalIn):
    nombre: str
    ruc: Optional[str] = None
    tipo_persona: Optional[str] = None
    regimen_iva: Optional[str] = None
    regimen_renta: Optional[str] = None
    mes_cierre: Optional[int] = None
    actividad: Optional[str] = None
    email: Optional[str] = None
    telefono: Optional[str] = None
    notas: Optional[str] = None
    plan_base: bool = True
    encargado: Optional[str] = None      # usuario del estudio a cargo del cliente


class EmpresaEdit(_FichaFiscalIn):
    nombre: Optional[str] = None
    ruc: Optional[str] = None
    tipo_persona: Optional[str] = None
    regimen_iva: Optional[str] = None
    regimen_renta: Optional[str] = None
    mes_cierre: Optional[int] = None
    actividad: Optional[str] = None
    email: Optional[str] = None
    telefono: Optional[str] = None
    notas: Optional[str] = None


def _ctx_usuario():
    """(usuario, rol) del request. ('' , 'ADMIN') si la seguridad está desactivada."""
    u = USUARIO_ACTUAL.get()
    r = ROL_ACTUAL.get()
    if u in ("", "sistema") and not r:
        return "", "ADMIN"
    return u, (r or "AUDITOR")


@app.get("/empresas", dependencies=[Perm("lectura")])
def empresas_listar():
    con = db_control()
    try:
        usuario, rol = _ctx_usuario()
        return empresas_mod.listar(con, usuario=usuario, solo_asignadas=(rol != "ADMIN"))
    finally:
        con.close()


@app.post("/empresas", status_code=201, dependencies=[Perm("cliente.tomar")])
def empresas_crear(e: EmpresaIn):
    con = db_control()
    try:
        usuario, rol = _ctx_usuario()
        ficha = e.model_dump(exclude={"plan_base", "encargado"}, exclude_none=True)
        actor = usuario or "sistema"
        # un operador que crea un cliente queda como encargado de ese cliente;
        # el ADMIN puede indicar otro encargado (o ninguno)
        encargado = e.encargado if rol == "ADMIN" else actor
        r = empresas_mod.crear(con, e.nombre, ficha=ficha, plan_base=e.plan_base,
                               encargado=encargado, usuario=actor)
        _SLUGS_CACHE["t"] = 0.0
        return r
    except ErrorEmpresa as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.get("/empresas/disponibles", dependencies=[Perm("lectura")])
def empresas_disponibles():
    con = db_control()
    try:
        return empresas_mod.disponibles(con)
    finally:
        con.close()


@app.post("/empresas/{slug}/reclamar", status_code=201, dependencies=[Perm("cliente.tomar")])
def empresa_reclamar(slug: str):
    con = db_control()
    try:
        usuario, _ = _ctx_usuario()
        if not usuario:
            raise HTTPException(400, "No hay un usuario en sesión")
        r = empresas_mod.reclamar(con, slug, usuario, actor=usuario)
        _SLUGS_CACHE["t"] = 0.0
        return r
    except ErrorEmpresa as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.get("/empresas/{slug}/equipo", dependencies=[Perm("*")])
def empresa_equipo(slug: str):
    con = db_control()
    try:
        if not empresas_mod.existe(con, slug):
            raise HTTPException(404, "La empresa no existe")
        return {"equipo": empresas_mod.equipo(con, slug),
                "usuarios": [dict(u) for u in seguridad.listar_usuarios(con)]}
    finally:
        con.close()


class AsignacionIn(BaseModel):
    usuario: str
    encargado: bool = False


@app.post("/empresas/{slug}/equipo", status_code=201, dependencies=[Perm("*")])
def empresa_asignar(slug: str, a: AsignacionIn):
    con = db_control()
    try:
        empresas_mod.asignar(con, slug, a.usuario, encargado=a.encargado,
                             actor=USUARIO_ACTUAL.get() or "sistema")
        return {"ok": True, "equipo": empresas_mod.equipo(con, slug)}
    except ErrorEmpresa as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.delete("/empresas/{slug}/equipo/{usuario}", dependencies=[Perm("*")])
def empresa_desasignar(slug: str, usuario: str):
    con = db_control()
    try:
        empresas_mod.desasignar(con, slug, usuario, actor=USUARIO_ACTUAL.get() or "sistema")
        return {"ok": True, "equipo": empresas_mod.equipo(con, slug)}
    finally:
        con.close()


@app.get("/estudio/tablero", dependencies=[Perm("lectura")])
def estudio_tablero(periodo: Optional[str] = None):
    from contabilidad import estudio as estudio_mod
    con = db_control()
    try:
        u, r = _ctx_usuario()
        return estudio_mod.tablero(con, periodo, usuario=u, rol=r)
    finally:
        con.close()


@app.get("/estudio/checklist", dependencies=[Perm("lectura")])
def estudio_checklist(periodo: Optional[str] = None):
    from contabilidad import estudio as estudio_mod
    con = db_control()
    try:
        u, r = _ctx_usuario()
        return estudio_mod.checklist(con, periodo, usuario=u, rol=r)
    finally:
        con.close()


@app.get("/estudio/cola", dependencies=[Perm("lectura")])
def estudio_cola(periodo: Optional[str] = None):
    """Trabajo pendiente priorizado para operar los clientes de la cartera."""
    from contabilidad import estudio as estudio_mod
    con = db_control()
    try:
        u, r = _ctx_usuario()
        return estudio_mod.cola_operativa(con, periodo, usuario=u, rol=r)
    finally:
        con.close()


@app.get("/estudio/avisos", dependencies=[Perm("lectura")])
def estudio_avisos(dias: int = 7):
    from contabilidad import estudio as estudio_mod
    con = db_control()
    try:
        u, r = _ctx_usuario()
        return estudio_mod.avisos(con, dias_aviso=dias, usuario=u, rol=r)
    finally:
        con.close()


@app.get("/estudio/calendario", dependencies=[Perm("lectura")])
def estudio_calendario(periodo: Optional[str] = None, anuales: bool = False):
    """Grilla clientes × obligaciones del mes, con semáforo presentado/pendiente."""
    from contabilidad import vencimientos as venc
    con = db_control()
    try:
        u, r = _ctx_usuario()
        return venc.calendario(con, periodo, usuario=u, rol=r, incluir_anuales=anuales)
    finally:
        con.close()


@app.get("/estudio/calendario/{slug}", dependencies=[Perm("lectura")])
def estudio_calendario_cliente(slug: str, anio: Optional[int] = None):
    from contabilidad import vencimientos as venc
    con = db_control()
    try:
        if not empresas_mod.puede_ver(con, slug, *_ctx_usuario()):
            raise HTTPException(403, "No tenés acceso a este cliente")
        return venc.calendario_cliente(con, slug, anio)
    finally:
        con.close()


@app.get("/estudio/obligaciones", dependencies=[Perm("lectura")])
def estudio_obligaciones():
    from contabilidad import vencimientos as venc
    return venc.catalogo_serializable()


class PresentacionIn(BaseModel):
    obligacion: str
    periodo: str
    presentado: Optional[bool] = None
    presentado_en: Optional[str] = None
    acuse: Optional[str] = None
    monto_declarado: Optional[float] = None
    pagado: Optional[bool] = None
    pagado_en: Optional[str] = None
    boleta: Optional[str] = None
    monto_pagado: Optional[float] = None
    no_aplica: Optional[bool] = None
    responsable: Optional[str] = None
    nota: Optional[str] = None


@app.put("/estudio/presentacion/{slug}", dependencies=[Perm("estudio.presentar")])
def estudio_presentacion_set(slug: str, p: PresentacionIn):
    from contabilidad import vencimientos as venc
    con = db_control()
    try:
        if not empresas_mod.puede_ver(con, slug, *_ctx_usuario()):
            raise HTTPException(403, "No tenés acceso a este cliente")
        u, _ = _ctx_usuario()
        cambios = p.model_dump(exclude={"obligacion", "periodo"}, exclude_none=True)
        try:
            return venc.marcar(con, slug, p.obligacion, p.periodo, cambios, usuario=u or "sistema")
        except ValueError as ex:
            raise HTTPException(400, str(ex))
    finally:
        con.close()


class FeriadoIn(BaseModel):
    fecha: str
    nombre: str
    laborable: bool = False
    fuente: str = "manual"


@app.get("/estudio/feriados", dependencies=[Perm("lectura")])
def estudio_feriados(anio: Optional[int] = None):
    from contabilidad import feriados as fer
    con = db_control()
    try:
        return fer.listar(anio, con)
    finally:
        con.close()


@app.put("/estudio/feriados", dependencies=[Perm("*")])
def estudio_feriados_set(f: FeriadoIn):
    from contabilidad import feriados as fer
    con = db_control()
    try:
        return fer.set_excepcion(con, f.fecha, f.nombre, int(f.laborable), f.fuente,
                                 USUARIO_ACTUAL.get() or "sistema")
    finally:
        con.close()


@app.delete("/estudio/feriados/{fecha}", dependencies=[Perm("*")])
def estudio_feriados_borrar(fecha: str):
    from contabilidad import feriados as fer
    con = db_control()
    try:
        fer.borrar_excepcion(con, fecha, USUARIO_ACTUAL.get() or "sistema")
        return {"ok": True}
    finally:
        con.close()


@app.post("/estudio/calendario/recalcular", dependencies=[Perm("*")])
def estudio_calendario_recalcular(periodo: Optional[str] = None):
    from contabilidad import vencimientos as venc
    con = db_control()
    try:
        return {"actualizadas": venc.recalcular(con, periodo)}
    finally:
        con.close()


_ESTUDIO_CFG = ("smtp_host", "smtp_port", "smtp_user", "smtp_from", "smtp_tls",
                "avisos_email_a", "avisos_email_activo", "py_venc_dias_aviso")


@app.get("/estudio/config", dependencies=[Perm("*")])
def estudio_config():
    con = db_control()
    try:
        d = {k: config.get(con, k, "") for k in _ESTUDIO_CFG}
        d["smtp_pass_set"] = bool(config.get(con, "smtp_pass", ""))
        return d
    finally:
        con.close()


class EstudioCfgIn(BaseModel):
    clave: str
    valor: str


@app.put("/estudio/config", dependencies=[Perm("*")])
def estudio_config_set(c: EstudioCfgIn):
    if c.clave not in _ESTUDIO_CFG and c.clave != "smtp_pass":
        raise HTTPException(400, "Parámetro no permitido")
    con = db_control()
    try:
        config.set(con, c.clave, c.valor)
        return {"ok": True}
    finally:
        con.close()


@app.post("/estudio/avisos/enviar", dependencies=[Perm("*")])
def estudio_avisos_enviar(forzar: bool = True):
    from contabilidad import notificaciones
    con = db_control()
    try:
        return notificaciones.enviar_avisos(con, forzar=forzar)
    finally:
        con.close()


@app.get("/estudio/diagnostico-ip", dependencies=[Perm("*")])
def diagnostico_ip(request: Request):
    """Qué cabeceras de IP llegan detrás del proxy y cuál usan los límites por IP."""
    h = request.headers
    return {"ip_usada": _ip_cliente(request),
            "cf_connecting_ip": h.get("cf-connecting-ip"),
            "true_client_ip": h.get("true-client-ip"),
            "x_forwarded_for": h.get("x-forwarded-for"),
            "conexion": request.client.host if request.client else None,
            "proxy_saltos": os.environ.get("ARANDUKA_PROXY_SALTOS") or None}


def _token_cron_ok(x_cron_token: str) -> None:
    import hmac
    esperado = os.environ.get("ARANDUKA_CRON_TOKEN", "")
    if not esperado or not hmac.compare_digest(x_cron_token.encode(), esperado.encode()):
        raise HTTPException(401, "token de cron inválido")


@app.post("/cron/sifen")
def cron_sifen(x_cron_token: str = Header("")):
    """Reintenta, en cada empresa, los DE que quedaron pendientes porque la SET
    no respondió (la SET da 72 h desde la firma para transmitir)."""
    _token_cron_ok(x_cron_token)
    control = db_control()
    try:
        slugs = [r["slug"] for r in control.execute("SELECT slug FROM empresa WHERE activa = 1")]
    finally:
        control.close()
    resultado = {}
    for slug in slugs:
        try:
            con = conectar_empresa(slug)
            inicializar(con)
        except Exception as e:      # base de una empresa caída: seguir con las demás
            resultado[slug] = {"error": str(e)[:200]}
            continue
        try:
            if fe.pendientes(con):
                resultado[slug] = fe.reintentar_pendientes(con, usuario="cron")
        except Exception as e:
            resultado[slug] = {"error": str(e)[:200]}
        finally:
            con.close()
    return {"empresas": resultado}


@app.post("/cron/avisos")
def cron_avisos(x_cron_token: str = Header("")):
    _token_cron_ok(x_cron_token)
    from contabilidad import notificaciones, salud
    con = db_control()
    try:
        r = notificaciones.enviar_avisos(con)
        salud.registrar_latido(con, "avisos")     # el trabajo corrió (haya o no mail que mandar)
        return r
    finally:
        con.close()


@app.post("/cron/latido/{trabajo}")
def cron_latido(trabajo: str, x_cron_token: str = Header("")):
    """Lo llama cada trabajo diario de GitHub Actions al terminar bien (ver contabilidad/salud.py)."""
    _token_cron_ok(x_cron_token)
    from contabilidad import salud
    con = db_control()
    try:
        return {"trabajo": trabajo, "latido": salud.registrar_latido(con, trabajo)}
    except ValueError as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.get("/salud")
def salud_general():
    """Chequeo de salud que SÍ toca la base (a diferencia de /version, que es el
    que usa Render: uno con base cada pocos segundos no dejaría dormir a Neon y
    gastaría las horas de cómputo del plan gratis)."""
    try:
        con = db_control()
        try:
            con.execute("SELECT 1").fetchone()
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "base": f"error: {type(e).__name__}"}, status_code=503)
    return {"ok": True, "base": "ok", "version": VERSION}


@app.get("/estudio/salud", dependencies=[Perm("*")])
def estudio_salud():
    """Estado de los trabajos diarios para el ADMIN; si alguno no corre, avisa por correo (1/día)."""
    from contabilidad import salud
    con = db_control()
    try:
        filas = salud.estado(con)
        alerta = salud.alertar(con) if any(f["ok"] is False for f in filas) else None
        return {"trabajos": filas, "problemas": [f["texto"] for f in filas if f["ok"] is False],
                "alerta": alerta}
    finally:
        con.close()


class TareaMesIn(BaseModel):
    periodo: str
    clave: str
    hecho: bool
    nota: Optional[str] = None


@app.put("/estudio/checklist/{slug}", dependencies=[Perm("estudio.presentar")])
def estudio_checklist_set(slug: str, t: TareaMesIn):
    from contabilidad import estudio as estudio_mod
    con = db_control()
    try:
        if not empresas_mod.puede_ver(con, slug, *_ctx_usuario()):
            raise HTTPException(403, "No tenés acceso a este cliente")
        estudio_mod.checklist_set(con, slug, t.periodo, t.clave, t.hecho, t.nota)
        return {"ok": True}
    finally:
        con.close()


# ---------- honorarios del estudio ----------
@app.get("/honorarios/aging", dependencies=[Perm("*")])
def honorarios_aging(a_fecha: Optional[str] = None):
    from contabilidad import honorarios as hon
    con = db_control()
    try:
        return hon.aging(con, a_fecha)
    finally:
        con.close()


class HonorarioPlanIn(BaseModel):
    monto: float
    moneda: str = "PYG"


class HonorarioIn(BaseModel):
    empresa_slug: str
    periodo: str
    monto: float
    concepto: str = "Honorarios contables"
    moneda: str = "PYG"
    notas: Optional[str] = None


@app.get("/honorarios/tablero", dependencies=[Perm("*")])
def honorarios_tablero(periodo: Optional[str] = None):
    from contabilidad import honorarios as hon
    con = db_control()
    try:
        return hon.tablero(con, periodo)
    finally:
        con.close()


@app.get("/honorarios", dependencies=[Perm("*")])
def honorarios_listar(periodo: Optional[str] = None):
    from contabilidad import honorarios as hon
    con = db_control()
    try:
        return hon.listar(con, periodo)
    finally:
        con.close()


@app.put("/empresas/{slug}/honorario-plan", dependencies=[Perm("*")])
def honorario_plan_set(slug: str, p: HonorarioPlanIn):
    from contabilidad import honorarios as hon
    con = db_control()
    try:
        if not empresas_mod.existe(con, slug):
            raise HTTPException(404, "La empresa no existe")
        return hon.plan_set(con, slug, p.monto, p.moneda)
    finally:
        con.close()


@app.post("/honorarios/generar", dependencies=[Perm("*")])
def honorarios_generar(periodo: str):
    from contabilidad import honorarios as hon
    con = db_control()
    try:
        return hon.generar_mes(con, periodo)
    finally:
        con.close()


@app.post("/honorarios", status_code=201, dependencies=[Perm("*")])
def honorarios_crear(h: HonorarioIn):
    from contabilidad import honorarios as hon
    con = db_control()
    try:
        return hon.registrar(con, h.empresa_slug, h.periodo, h.monto,
                             concepto=h.concepto, moneda=h.moneda, notas=h.notas)
    finally:
        con.close()


@app.post("/honorarios/{hon_id}/emitir", dependencies=[Perm("*")])
def honorarios_emitir(hon_id: int, numero: Optional[str] = None):
    from contabilidad import honorarios as hon
    con = db_control()
    try:
        return hon.marcar_emitido(con, hon_id, numero)
    finally:
        con.close()


@app.post("/honorarios/{hon_id}/pagar", dependencies=[Perm("*")])
def honorarios_pagar(hon_id: int, fecha: Optional[str] = None, monto_cobrado: Optional[float] = None):
    from contabilidad import honorarios as hon
    con = db_control()
    try:
        return hon.marcar_pagado(con, hon_id, fecha, monto_cobrado=monto_cobrado)
    finally:
        con.close()


@app.put("/empresas/{slug}", dependencies=[Perm("*")])
def empresas_editar(slug: str, e: EmpresaEdit):
    con = db_control()
    try:
        r = empresas_mod.actualizar(con, slug, e.model_dump(exclude_none=True))
        _SLUGS_CACHE["t"] = 0.0
        return r
    except ErrorEmpresa as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.post("/empresas/{slug}/archivar", dependencies=[Perm("*")])
def empresas_archivar(slug: str, activa: bool = True):
    con = db_control()
    try:
        empresas_mod.archivar(con, slug, activa)
        _SLUGS_CACHE["t"] = 0.0
        return {"ok": True}
    except ErrorEmpresa as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.delete("/empresas/{slug}", dependencies=[Perm("*")])
def empresas_eliminar(slug: str, confirmar: str = ""):
    if confirmar != slug:
        raise HTTPException(400, "Para borrar, pasá ?confirmar=<slug> (borra TODA la base de esa empresa).")
    con = db_control()
    try:
        empresas_mod.eliminar(con, slug)
        _SLUGS_CACHE["t"] = 0.0
        return {"ok": True}
    except ErrorEmpresa as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.get("/parametros", dependencies=[Perm("lectura")])
def listar_parametros(request: Request):
    usr = getattr(request.state, "usuario", None)
    editor = usr is None or seguridad.tiene_permiso(usr["rol"], "parametro.editar")
    con = db()
    try:
        return {r["clave"]: r["valor"] for r in con.execute("SELECT clave, valor FROM parametro")
                if r["clave"] not in _PARAMS_SECRETOS
                and (editor or r["clave"] not in _PARAMS_SOLO_EDITOR)}
    finally:
        con.close()


@app.put("/parametros/{clave}", dependencies=[Perm("parametro.editar")])
def set_parametro(clave: str, valor: str, request: Request):
    usr = getattr(request.state, "usuario", None)
    if (usr is not None and clave.startswith(_PARAMS_SOLO_ADMIN)
            and not seguridad.tiene_permiso(usr["rol"], "*")):
        raise HTTPException(403, f"El parámetro '{clave}' solo lo cambia un administrador")
    con = db()
    try:
        config.set(con, clave, valor)
        return {"clave": clave, "valor": config.get(con, clave)}
    finally:
        con.close()


# ---------- nómina ----------
class EmpleadoIn(BaseModel):
    nombre: str
    salario_base: float
    ci: Optional[str] = None
    fecha_ingreso: Optional[str] = None
    cargo: Optional[str] = None
    hijos: int = 0
    aporta_ips: bool = True
    regimen_irp: bool = False
    forma_pago: str = "transferencia"
    permitir_bajo_minimo: bool = False


class NovedadesIn(BaseModel):
    dias_trabajados: float = 30
    horas_extra_diurnas: float = 0
    horas_extra_nocturnas: float = 0
    horas_feriado: float = 0
    comisiones: float = 0
    gratificaciones: float = 0
    otros_devengos: float = 0
    anticipos: float = 0
    otras_deducciones: float = 0


class CalcularNominaIn(BaseModel):
    empleado_id: int
    periodo: str
    fecha_pago: str
    novedades: Optional[NovedadesIn] = None


@app.get("/empleados", dependencies=[Perm("lectura")])
def listar_empleados():
    con = db()
    try:
        return nomina.listar_empleados(con)
    finally:
        con.close()


@app.post("/empleados", status_code=201, dependencies=[Perm("empleado.gestionar")])
def crear_empleado(e: EmpleadoIn):
    con = db()
    try:
        eid = nomina.crear_empleado(con, e.nombre, e.salario_base, ci=e.ci,
                                    fecha_ingreso=e.fecha_ingreso, cargo=e.cargo, hijos=e.hijos,
                                    aporta_ips=e.aporta_ips, regimen_irp=e.regimen_irp,
                                    forma_pago=e.forma_pago,
                                    permitir_bajo_minimo=e.permitir_bajo_minimo)
        return dict(nomina.obtener_empleado(con, eid))
    except ErrorNomina as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.post("/nominas/calcular", status_code=201, dependencies=[Perm("nomina.calcular")])
def calcular_nomina_ep(c: CalcularNominaIn):
    con = db()
    try:
        nid = nomina.calcular(con, c.empleado_id, c.periodo, c.fecha_pago,
                              c.novedades.model_dump() if c.novedades else None)
        return nomina.recibo(con, nid)
    except ErrorNomina as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.get("/nominas/{nomina_id}/recibo", dependencies=[Perm("lectura")])
def ver_recibo(nomina_id: int):
    con = db()
    try:
        return nomina.recibo(con, nomina_id)
    except ErrorNomina as ex:
        raise HTTPException(404, str(ex))
    finally:
        con.close()


@app.post("/nominas/{nomina_id}/contabilizar", dependencies=[Perm("nomina.contabilizar")])
def contabilizar_nomina_ep(nomina_id: int, fecha: Optional[str] = None):
    con = db()
    try:
        return {"asiento_id": nomina.contabilizar(con, nomina_id, fecha)}
    except ErrorNomina as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.post("/nominas/{nomina_id}/pagar", dependencies=[Perm("nomina.pagar")])
def pagar_nomina_ep(nomina_id: int, fecha: str, cuenta_tesoreria: str = "5720"):
    con = db()
    try:
        return {"asiento_id": nomina.pagar(con, nomina_id, fecha, cuenta_tesoreria=cuenta_tesoreria)}
    except ErrorNomina as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.post("/nominas/{nomina_id}/anular", dependencies=[Perm("nomina.contabilizar")])
def anular_nomina_ep(nomina_id: int):
    con = db()
    try:
        nomina.anular(con, nomina_id)
        return {"ok": True}
    except ErrorNomina as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.get("/nominas/mes/{periodo}", dependencies=[Perm("lectura")])
def nominas_mes_resumen(periodo: str):
    con = db()
    try:
        return nomina.resumen_mes(con, periodo)
    finally:
        con.close()


@app.post("/nominas/mes/{periodo}/calcular", dependencies=[Perm("nomina.calcular")])
def nominas_mes_calcular(periodo: str, fecha_pago: str):
    con = db()
    try:
        return nomina.calcular_mes(con, periodo, fecha_pago)
    finally:
        con.close()


@app.post("/nominas/mes/{periodo}/contabilizar", dependencies=[Perm("nomina.contabilizar")])
def nominas_mes_contabilizar(periodo: str, fecha: Optional[str] = None):
    con = db()
    try:
        return nomina.contabilizar_mes(con, periodo, fecha)
    finally:
        con.close()


@app.post("/nominas/mes/{periodo}/pagar", dependencies=[Perm("nomina.pagar")])
def nominas_mes_pagar(periodo: str, fecha: str, cuenta_tesoreria: str = "5720"):
    con = db()
    try:
        return nomina.pagar_mes(con, periodo, fecha, cuenta_tesoreria=cuenta_tesoreria)
    finally:
        con.close()


@app.get("/empleados/{empleado_id}/vacaciones-saldo", dependencies=[Perm("lectura")])
def empleado_saldo_vacaciones(empleado_id: int, a_fecha: Optional[str] = None):
    from contabilidad import liquidaciones
    con = db()
    try:
        return liquidaciones.saldo_vacaciones(con, empleado_id, a_fecha)
    except liquidaciones.ErrorLiquidacion as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.post("/empleados/{empleado_id}/aguinaldo", status_code=201, dependencies=[Perm("nomina.calcular")])
def aguinaldo_ep(empleado_id: int, anio: int, fecha_pago: str):
    con = db()
    try:
        nid = nomina.calcular_aguinaldo(con, empleado_id, anio, fecha_pago)
        return nomina.recibo(con, nid)
    except ErrorNomina as ex:
        raise HTTPException(400, str(ex))
    finally:
        con.close()


@app.get("/aguinaldos/{anio}", dependencies=[Perm("lectura")])
def aguinaldos_resumen(anio: int):
    con = db()
    try:
        return nomina.resumen_aguinaldo(con, anio)
    finally:
        con.close()


@app.post("/aguinaldos/generar", dependencies=[Perm("nomina.calcular")])
def aguinaldos_generar(anio: int, fecha_pago: str):
    con = db()
    try:
        return nomina.generar_aguinaldos(con, anio, fecha_pago)
    finally:
        con.close()


@app.get("/nominas/libro-sueldos", dependencies=[Perm("lectura")])
def libro_sueldos_ep(periodo: str):
    con = db()
    try:
        return nomina.libro_sueldos(con, periodo)
    finally:
        con.close()


@app.get("/nominas/planilla-ips", dependencies=[Perm("lectura")])
def planilla_ips_ep(periodo: str):
    con = db()
    try:
        return nomina.planilla_ips(con, periodo)
    finally:
        con.close()


# ---------- reportes ----------
@app.get("/reportes/mayor/{cuenta}", dependencies=[Perm("lectura")])
def r_mayor(cuenta: str, desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return reportes.mayor(con, cuenta, desde, hasta)
    finally:
        con.close()


@app.get("/reportes/balance-comprobacion", dependencies=[Perm("lectura")])
def r_balance_comprobacion(desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return reportes.balance_comprobacion(con, desde, hasta)
    finally:
        con.close()


@app.get("/reportes/balance-general", dependencies=[Perm("lectura")])
def r_balance_general(hasta: Optional[str] = None):
    con = db()
    try:
        return reportes.balance_general(con, hasta)
    finally:
        con.close()


@app.get("/reportes/estado-resultados", dependencies=[Perm("lectura")])
def r_estado_resultados(desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return reportes.estado_resultados(con, desde, hasta, sin_regularizacion=True)
    finally:
        con.close()


@app.get("/reportes/flujo-efectivo", dependencies=[Perm("lectura")])
def r_flujo_efectivo(desde: str, hasta: str):
    con = db()
    try:
        return reportes.flujo_efectivo(con, desde, hasta)
    finally:
        con.close()


@app.get("/reportes/estado-patrimonio", dependencies=[Perm("lectura")])
def r_estado_patrimonio(desde: str, hasta: str):
    con = db()
    try:
        return reportes.estado_patrimonio(con, desde, hasta)
    finally:
        con.close()


@app.get("/reportes/libro-mayor", dependencies=[Perm("lectura")])
def r_libro_mayor(desde: Optional[str] = None, hasta: Optional[str] = None,
                  incluir_sin_movimiento: bool = False):
    con = db()
    try:
        return reportes.libro_mayor(con, desde, hasta, incluir_sin_movimiento)
    finally:
        con.close()


@app.get("/ejercicios", dependencies=[Perm("lectura")])
def r_ejercicios():
    con = db()
    try:
        return [dict(r) for r in con.execute("SELECT * FROM ejercicio ORDER BY anio DESC")]
    finally:
        con.close()


@app.post("/ejercicios", status_code=201, dependencies=[Perm("asiento.crear")])
def abrir_ejercicio(anio: int):
    """Abre un ejercicio contable (año). Idempotente."""
    con = db()
    try:
        asientos.asegurar_ejercicio(con, anio)
        con.commit()
        return dict(con.execute("SELECT * FROM ejercicio WHERE anio = ?", (anio,)).fetchone())
    finally:
        con.close()


# ---------- facturas (compra / venta) ----------
# topes: un importe absurdo (1e300) daba un 500 al guardar en vez de un 422
_MONTO_MAX = 1e13       # diez billones de guaraníes por línea

class ItemIn(BaseModel):
    descripcion: str = Field(max_length=500)
    precio_unitario: float = Field(ge=-_MONTO_MAX, le=_MONTO_MAX)
    cantidad: float = Field(1, gt=0, le=1e9)
    iva_tasa: float = 0.10
    afectacion_iva: Optional[str] = None   # solo si iva_tasa==0: 'EXENTA' | 'EXPORTACION'
    sku: Optional[str] = None   # si coincide con un producto de inventario, mueve stock


class FacturaIn(BaseModel):
    tipo: str                       # COMPRA / VENTA
    tercero_id: int
    numero: str = Field(min_length=1, max_length=50)
    fecha: str
    items: list[ItemIn]
    timbrado: Optional[str] = None
    condicion: str = "CONTADO"      # CONTADO / CREDITO
    cuenta: Optional[str] = None
    pagar_inmediato: Optional[bool] = None
    cuenta_tesoreria: str = "5720"
    emitir_de: bool = False
    origen: str = "MANUAL"
    imagen: Optional[str] = None
    subtipo: str = "LOCAL"                 # LOCAL | IMPORTACION | SERVICIO_EXTERIOR
    autoliquidar_iva: bool = False         # autofactura de servicio del exterior (opt-in)
    retener_inr: bool = False              # INR del servicio del exterior (sin banco/procesadora)
    centro_costo: Optional[str] = None     # centro de la línea de ingreso/gasto
    cdc: Optional[str] = None              # CDC si es un comprobante electrónico SIFEN
    borrador_id: Optional[int] = None      # viene de la bandeja de facturas leídas


FACTURAS_DIR = WEB_DIR.parent / "data" / "facturas"


@app.get("/facturas", dependencies=[Perm("lectura")])
def listar_facturas(tipo: Optional[str] = None, desde: Optional[str] = None,
                    hasta: Optional[str] = None, orden: str = "asc"):
    con = db()
    try:
        return facturas_mod.listar(con, tipo, desde, hasta, orden=orden)
    finally:
        con.close()


@app.get("/facturas/sugerir-cuenta", dependencies=[Perm("lectura")])
def facturas_sugerir_cuenta(tipo: str, tercero_id: Optional[int] = None, texto: str = ""):
    con = db()
    try:
        return {"cuenta": facturas_mod.sugerir_cuenta(con, tipo, tercero_id, None, texto)}
    finally:
        con.close()


@app.get("/facturas/{factura_id}", dependencies=[Perm("lectura")])
def ver_factura(factura_id: int):
    con = db()
    try:
        return facturas_mod.obtener(con, factura_id)
    except ErrorFactura as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.post("/facturas", status_code=201, dependencies=[Perm("cartera.documento")])
def crear_factura(f: FacturaIn):
    con = db()
    try:
        fid = facturas_mod.registrar(
            con, f.tipo, f.tercero_id, f.numero, f.fecha,
            [Item(**i.model_dump()) for i in f.items],
            timbrado=f.timbrado, condicion=f.condicion, cuenta=f.cuenta,
            pagar_inmediato=f.pagar_inmediato, cuenta_tesoreria=f.cuenta_tesoreria,
            emitir_de=f.emitir_de, origen=f.origen, imagen=f.imagen,
            subtipo=f.subtipo, autoliquidar_iva=f.autoliquidar_iva,
            centro_costo=f.centro_costo, retener_inr=f.retener_inr, cdc=f.cdc)
        if f.borrador_id:
            from contabilidad import lote_facturas
            lote_facturas.marcar_registrada(con, f.borrador_id, fid)
        return facturas_mod.obtener(con, fid)
    except ErrorFactura as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/facturas/{factura_id}/anular", dependencies=[Perm("cartera.documento")])
def anular_factura(factura_id: int, fecha: Optional[str] = None):
    con = db()
    try:
        facturas_mod.anular(con, factura_id, fecha)
        return {"ok": True}
    except ErrorFactura as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/facturas/candidatas-exportacion", dependencies=[Perm("lectura")])
def facturas_candidatas_exportacion(desde: Optional[str] = None, hasta: Optional[str] = None):
    """Ventas con algún importe exento, para que el contador revise a mano si
    alguna en realidad era una exportación (no se reclasifica solo)."""
    con = db()
    try:
        return facturas_mod.candidatas_exportacion_a_revisar(con, desde, hasta)
    finally:
        con.close()


# ---------- importaciones (el IVA se paga en la Aduana, no lo factura el exterior) ----------
class DespachoImportacionIn(BaseModel):
    tercero_id: int
    numero_di: str
    fecha: str
    base_imponible_iva: Optional[float] = None   # sin ella: CIF + aranceles + tasas (+30 % casual)
    iva_pagado: float
    iva_tasa: float = 0.10
    importador_casual: bool = False
    valor_cif: float = 0.0
    aranceles: float = 0.0
    tasas_aduaneras: float = 0.0
    aduana: Optional[str] = None
    moneda_origen: str = "USD"
    tipo_cambio: Optional[float] = None
    cuenta_bien: str
    condicion: str = "CONTADO"


@app.post("/importaciones", status_code=201, dependencies=[Perm("cartera.documento")])
def crear_importacion(d: DespachoImportacionIn):
    con = db()
    try:
        fid = importaciones_mod.registrar_despacho(con, **d.model_dump(),
                                                   usuario=USUARIO_ACTUAL.get() or "sistema")
        return importaciones_mod.obtener(con, fid)
    except (ErrorFactura, importaciones_mod.ErrorImportacion) as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/importaciones", dependencies=[Perm("lectura")])
def listar_importaciones(desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return importaciones_mod.listar(con, desde, hasta)
    finally:
        con.close()


@app.get("/importaciones/{factura_id}", dependencies=[Perm("lectura")])
def ver_importacion(factura_id: int):
    con = db()
    try:
        return importaciones_mod.obtener(con, factura_id)
    except (ErrorFactura, importaciones_mod.ErrorImportacion) as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.post("/importaciones/{factura_id}/anular", dependencies=[Perm("cartera.documento")])
def anular_importacion(factura_id: int, fecha: Optional[str] = None):
    con = db()
    try:
        importaciones_mod.anular(con, factura_id, fecha)
        return {"ok": True}
    except ErrorFactura as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.put("/facturas/{factura_id}", dependencies=[Perm("cartera.documento")])
def editar_factura(factura_id: int, f: FacturaIn):
    con = db()
    try:
        fid = facturas_mod.editar(
            con, factura_id, tercero_id=f.tercero_id, numero=f.numero, fecha=f.fecha,
            items=[Item(**i.model_dump()) for i in f.items], timbrado=f.timbrado,
            condicion=f.condicion, cuenta=f.cuenta, emitir_de=f.emitir_de,
            # si el pedido no trae el campo, la factura conserva su centro
            centro_costo=f.centro_costo if "centro_costo" in f.model_fields_set else "")
        return facturas_mod.obtener(con, fid)
    except ErrorFactura as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


class CuentaFacturaIn(BaseModel):
    cuenta: str


@app.patch("/facturas/{factura_id}/cuenta", dependencies=[Perm("cartera.documento")])
def reimputar_factura(factura_id: int, c: CuentaFacturaIn):
    con = db()
    try:
        facturas_mod.reimputar(con, factura_id, c.cuenta)
        return {"ok": True, "cuenta": c.cuenta}
    except ErrorFactura as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


class CentroFacturaIn(BaseModel):
    centro_costo: Optional[str] = None


@app.patch("/facturas/{factura_id}/centro", dependencies=[Perm("cartera.documento")])
def centro_factura(factura_id: int, c: CentroFacturaIn):
    con = db()
    try:
        facturas_mod.asignar_centro(con, factura_id, c.centro_costo)
        return {"ok": True, "centro_costo": c.centro_costo or None}
    except ErrorFactura as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.delete("/facturas/{factura_id}", dependencies=[Perm("cartera.documento")])
def eliminar_factura(factura_id: int):
    con = db()
    try:
        facturas_mod.eliminar(con, factura_id)
        return {"ok": True}
    except ErrorFactura as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


def _completar_borrador(con, campos: dict, motor, aviso, nombre_adjunto) -> dict:
    """Lo que sigue a leer una factura (foto u XML): compra o venta, tercero,
    nombre sugerido y cuenta sugerida. Devuelve la respuesta para el formulario."""
    # ¿es compra o venta? -> comparar el RUC del emisor con el nuestro
    nuestro = (config.get(con, "fe_ruc", "") or "").lstrip("0")
    emi = (campos.get("ruc_emisor") or "").split("-")[0].lstrip("0")
    campos["tipo"] = "VENTA" if (emi and emi == nuestro) else "COMPRA"
    # el "otro" es el tercero de la factura
    ruc_tercero = campos.get("ruc_receptor") if campos["tipo"] == "VENTA" else campos.get("ruc_emisor")
    campos["ruc"] = ruc_tercero
    tercero = None
    rol = "CLIENTE" if campos["tipo"] == "VENTA" else "PROVEEDOR"
    if ruc_tercero:
        row = con.execute(
            "SELECT id, nombre FROM tercero WHERE tipo = ? AND (nif = ? OR nif = ?)",
            (rol, ruc_tercero, ruc_tercero.split("-")[0])).fetchone()
        if row:
            tercero = {"id": row["id"], "nombre": row["nombre"]}
        elif not campos.get("nombre_receptor" if campos["tipo"] == "VENTA" else "nombre_emisor"):
            # buscar la razón social en el padrón RUC (base de control)
            try:
                from contabilidad import padron as padron_mod
                ctrl = db_control()
                try:
                    info = padron_mod.consultar(ctrl, ruc_tercero.split("-")[0])
                finally:
                    ctrl.close()
                if info.get("nombre"):
                    campos["nombre_tercero_sugerido"] = info["nombre"]
            except Exception:
                pass
    # si el OCR ya trajo el nombre del tercero, ofrecerlo como sugerencia
    nom_ocr = campos.get("nombre_receptor" if campos["tipo"] == "VENTA" else "nombre_emisor")
    if nom_ocr and "nombre_tercero_sugerido" not in campos:
        campos["nombre_tercero_sugerido"] = nom_ocr
    texto_ocr = " ".join(str(campos.get(k) or "") for k in ("nombre_emisor", "nombre_receptor",
                         "nombre_tercero_sugerido", "detalle", "concepto"))
    cuenta_sugerida, cuenta_motivo = facturas_mod.sugerir_cuenta_detalle(
        con, campos["tipo"], tercero["id"] if tercero else None,
        campos.get("items"), texto_ocr, campos.get("rubro"),
        cuenta_ia=campos.get("cuenta_sugerida"))
    return {"imagen": nombre_adjunto, "campos": campos, "motor": motor,
            "tipo": campos["tipo"], "rol": rol, "ruc_tercero": ruc_tercero,
            "tercero": tercero, "aviso": aviso, "cuenta_sugerida": cuenta_sugerida,
            "cuenta_motivo": cuenta_motivo}


# Fotos por IP cada 5 minutos. Un estudio entero suele salir por UNA sola IP, así
# que el tope es por oficina, no por persona: configurable para cargas grandes.
_OCR_POR_5MIN = int(os.environ.get("ARANDUKA_OCR_LIMITE", "60"))


def _configurar_ocr(con) -> None:
    """Prepara el lector (claves de IA, modelo, plan de cuentas) con la
    configuración de la empresa de `con`."""
    _ia = config.get(con, "ocr_ia_activo", "1") == "1"
    _ocr_key = (os.environ.get("ARANDUKA_OCR_API_KEY") or os.environ.get("ANTHROPIC_API_KEY") or "")
    _gem_key = ocr_mod.claves_del_entorno(("ARANDUKA_GEMINI_API_KEY", "GEMINI_API_KEY"))
    ocr_mod.configurar_vision(_ocr_key if (_ia and _ocr_key) else "",
                              config.get(con, "ocr_ia_modelo", "claude-sonnet-5"),
                              os.environ.get("ARANDUKA_OCR_WORKSPACE", ""))
    ocr_mod.configurar_gemini(_gem_key if _ia else "",
                              config.get(con, "ocr_gemini_modelo", "gemini-flash-lite-latest"))
    # las demás IA gratis (Groq, OpenRouter, Mistral) que tengan clave en el entorno
    ocr_mod.configurar_libres(_ia)
    ocr_mod.configurar_consenso(config.get(con, "ocr_consenso", "dudosa"))
    # pasarle el plan de cuentas de la empresa al modelo para que elija el código exacto
    try:
        ocr_mod.configurar_cuentas([
            dict(x) for x in con.execute(
                "SELECT codigo, nombre, naturaleza FROM cuenta "
                "WHERE activa = 1 AND imputable = 1 AND naturaleza IN ('GASTO','INGRESO','ACTIVO','PASIVO') "
                "ORDER BY naturaleza, codigo")])
    except Exception:
        ocr_mod.configurar_cuentas(None)


def _leer_con_ocr(con, ruta: Path, nombre_adjunto: str) -> dict:
    """Lee la factura del archivo `ruta` y devuelve el borrador para el formulario."""
    _configurar_ocr(con)
    try:
        r = ocr_mod.extraer(str(ruta))
        campos, motor, aviso = r["campos"], r["motor"], None
    except ocr_mod.ErrorOCR as e:
        campos, motor, aviso = ocr_mod.parsear_texto(""), None, str(e)
    try:
        print(f"[OCR] motor={motor} conf={campos.get('confianza')} "
              f"items={len(campos.get('items') or [])} total={campos.get('total')} "
              f"dudoso={campos.get('monto_dudoso')} "
              f"rubro={campos.get('rubro')} num={campos.get('numero')} aviso={aviso}")
    except Exception:
        pass
    return _completar_borrador(con, campos, motor, aviso, nombre_adjunto)


@app.post("/facturas/ocr", dependencies=[Perm("cartera.documento"), LimiteIP("ocr", _OCR_POR_5MIN, 300)])
async def factura_ocr(archivo: UploadFile = File(...)):
    """Sube la foto de una factura y devuelve un borrador con los datos leídos."""
    from contabilidad import adjuntos as adjuntos_mod
    import tempfile
    crudo = await archivo.read(adjuntos_mod.MAX_BYTES + 1)
    try:
        guardado, ext = adjuntos_mod.preparar(crudo)
    except adjuntos_mod.ErrorAdjunto as e:
        raise HTTPException(400, str(e))
    con = db()
    # el OCR lee el original (más resolución) desde un temporal que se borra al final
    fd, tmp = tempfile.mkstemp(suffix=ext if ext == ".pdf" else os.path.splitext(
        archivo.filename or "")[1].lower() or ".jpg")
    with os.fdopen(fd, "wb") as fh:
        fh.write(crudo)
    destino = Path(tmp)
    try:
        nombre_adjunto = adjuntos_mod.guardar(con, guardado, ext)
        return _leer_con_ocr(con, destino, nombre_adjunto)
    finally:
        con.close()
        try:
            destino.unlink()
        except OSError:
            pass


# ---------- bandeja de facturas leídas en lote ----------
# Las fotos se leen en segundo plano con dos hilos por proceso (las IA tienen
# cupo por minuto: más hilos solo generan esperas). La cola vive en memoria; si
# el servidor se reinicia, lo que quedó a medias se vuelve a encolar al listar.
import queue as _queue
import threading as _threading

_LOTE_COLA: "_queue.Queue[tuple[str | None, int]]" = _queue.Queue()
_LOTE_ENCOLADOS: set = set()
_LOTE_LOCK = _threading.Lock()
_LOTE_HILOS: list = []
_LOTE_HILOS_N = 2
# El lector se configura a nivel de módulo (plan de cuentas de la empresa, IA
# activas): dos hilos solo leen a la vez si son de la MISMA empresa.
_LOTE_OCR = _threading.Condition()
_LOTE_OCR_EN_USO = {"slug": None, "n": 0}


def _lote_leer(con, slug, ruta: Path, nombre_adjunto: str) -> dict:
    with _LOTE_OCR:
        while _LOTE_OCR_EN_USO["n"] and _LOTE_OCR_EN_USO["slug"] != slug:
            _LOTE_OCR.wait()
        _LOTE_OCR_EN_USO["slug"] = slug
        _LOTE_OCR_EN_USO["n"] += 1
    try:
        return _leer_con_ocr(con, ruta, nombre_adjunto)
    finally:
        with _LOTE_OCR:
            _LOTE_OCR_EN_USO["n"] -= 1
            _LOTE_OCR.notify_all()


def _lote_con(slug):
    con = conectar_empresa(slug) if slug else conectar()
    inicializar(con)
    return con


def _lote_procesar(slug, borrador_id: int) -> None:
    from contabilidad import adjuntos as adjuntos_mod, lote_facturas
    import tempfile
    con = _lote_con(slug)
    tmp = None
    try:
        r = lote_facturas.tomar(con, borrador_id)
        if r is None:
            return
        try:
            datos = adjuntos_mod.leer(con, r["imagen"]) if r["imagen"] else None
            if datos is None:
                raise RuntimeError("no se encontró el archivo subido")
            ext = ".pdf" if datos[1] == "application/pdf" else (
                ".png" if datos[1] == "image/png" else ".jpg")
            fd, tmp = tempfile.mkstemp(suffix=ext)
            with os.fdopen(fd, "wb") as fh:
                fh.write(datos[0])
            res = _lote_leer(con, slug, Path(tmp), r["imagen"])
            lote_facturas.guardar_lectura(con, borrador_id, res)
        except Exception as e:      # cualquier falla queda en el borrador, no en el hilo
            try:
                con.rollback()
            except Exception:
                pass
            lote_facturas.guardar_error(con, borrador_id, f"No se pudo leer: {e}")
    finally:
        con.close()
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _lote_hilo() -> None:
    while True:
        slug, bid = _LOTE_COLA.get()
        try:
            _lote_procesar(slug, bid)
        except Exception as e:
            print(f"[lote] borrador {bid}: {e}")
        finally:
            with _LOTE_LOCK:
                _LOTE_ENCOLADOS.discard((slug, bid))


def _lote_encolar(slug, borrador_id: int) -> None:
    with _LOTE_LOCK:
        if (slug, borrador_id) in _LOTE_ENCOLADOS:
            return
        _LOTE_ENCOLADOS.add((slug, borrador_id))
        _LOTE_HILOS[:] = [t for t in _LOTE_HILOS if t.is_alive()]
        while len(_LOTE_HILOS) < _LOTE_HILOS_N:
            t = _threading.Thread(target=_lote_hilo, daemon=True, name="lote-facturas")
            t.start()
            _LOTE_HILOS.append(t)
    _LOTE_COLA.put((slug, borrador_id))


@app.post("/facturas-lote", status_code=201,
          dependencies=[Perm("cartera.documento"), LimiteIP("ocr", _OCR_POR_5MIN, 300)])
async def subir_a_bandeja(request: Request, archivo: UploadFile = File(...)):
    """Sube UNA foto/PDF/XML a la bandeja: se lee en segundo plano y queda para
    revisar. La pantalla llama una vez por archivo (hasta 50 seguidos)."""
    from contabilidad import adjuntos as adjuntos_mod, de_recibidos, lote_facturas
    nombre = (archivo.filename or "archivo")[:200]
    crudo = await archivo.read(adjuntos_mod.MAX_BYTES + 1)
    con = db()
    try:
        try:
            if nombre.lower().endswith(".xml"):
                # el XML se lee al instante, sin IA
                try:
                    if len(crudo) > 2_000_000:
                        raise ErrorFE("El XML es demasiado grande")
                    campos = de_recibidos.borrador_compra(con, crudo.decode("utf-8-sig"),
                                                          _quien(request))
                    adj = adjuntos_mod.guardar(con, crudo, ".xml")
                    res = _completar_borrador(con, campos, "XML SIFEN", None, adj)
                    bid = lote_facturas.crear(con, nombre, adj, usuario=_quien(request),
                                              estado="LISTO", resultado=res)
                except (ErrorFE, UnicodeDecodeError, adjuntos_mod.ErrorAdjunto) as e:
                    msg = "El XML no está en UTF-8" if isinstance(e, UnicodeDecodeError) else str(e)
                    bid = lote_facturas.crear(con, nombre, None, usuario=_quien(request),
                                              estado="ERROR", error=msg)
                return {"id": bid}
            try:
                guardado, ext = adjuntos_mod.preparar(crudo)
            except adjuntos_mod.ErrorAdjunto as e:
                raise HTTPException(400, f"{nombre}: {e}")
            if lote_facturas.abiertos(con) >= lote_facturas.MAX_EN_BANDEJA:
                raise lote_facturas.ErrorLote("La bandeja está llena: revisá o descartá facturas")
            adj = adjuntos_mod.guardar(con, guardado, ext)
            bid = lote_facturas.crear(con, nombre, adj, usuario=_quien(request))
        except lote_facturas.ErrorLote as e:
            raise HTTPException(400, str(e))
        _lote_encolar(EMPRESA_ACTUAL.get(), bid)
        return {"id": bid}
    finally:
        con.close()


@app.get("/facturas-lote", dependencies=[Perm("lectura")])
def listar_bandeja():
    from contabilidad import lote_facturas
    slug = EMPRESA_ACTUAL.get()
    con = db()
    try:
        with _LOTE_LOCK:
            en_cola = {b for s_, b in _LOTE_ENCOLADOS if s_ == slug}
        for bid in lote_facturas.interrumpidos(con, en_cola):
            _lote_encolar(slug, bid)
        return lote_facturas.listar(con)
    finally:
        con.close()


@app.get("/facturas-lote/{borrador_id}", dependencies=[Perm("lectura")])
def ver_borrador(borrador_id: int):
    from contabilidad import lote_facturas
    con = db()
    try:
        return lote_facturas.obtener(con, borrador_id)
    except lote_facturas.ErrorLote as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/facturas-lote/{borrador_id}/reintentar", dependencies=[Perm("cartera.documento")])
def reintentar_borrador(borrador_id: int):
    from contabilidad import lote_facturas
    con = db()
    try:
        lote_facturas.reintentar(con, borrador_id)
    except lote_facturas.ErrorLote as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()
    _lote_encolar(EMPRESA_ACTUAL.get(), borrador_id)
    return {"ok": True}


@app.delete("/facturas-lote/{borrador_id}", dependencies=[Perm("cartera.documento")])
def descartar_borrador(borrador_id: int):
    from contabilidad import lote_facturas
    con = db()
    try:
        lote_facturas.descartar(con, borrador_id)
        return {"ok": True}
    except lote_facturas.ErrorLote as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/facturas/xml", dependencies=[Perm("cartera.documento"), LimiteIP("ocr", _OCR_POR_5MIN, 300)])
async def factura_xml(request: Request, archivo: UploadFile = File(...)):
    """Carga una factura electrónica recibida a partir de su XML SIFEN: lee CDC,
    emisor, timbrado, ítems y totales, controla que sea para esta empresa y que
    no esté ya cargada, y guarda el XML en "Facturas electrónicas recibidas"
    (documento legal, 5 años)."""
    from contabilidad import adjuntos as adjuntos_mod, de_recibidos
    crudo = await archivo.read(2_000_001)
    if len(crudo) > 2_000_000:
        raise HTTPException(413, "El XML es demasiado grande")
    try:
        texto = crudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, "El XML no está en UTF-8")
    con = db()
    try:
        try:
            campos = de_recibidos.borrador_compra(con, texto, _quien(request))
            nombre_adjunto = adjuntos_mod.guardar(con, crudo, ".xml")
        except (ErrorFE, adjuntos_mod.ErrorAdjunto) as e:
            raise HTTPException(400, str(e))
        return _completar_borrador(con, campos, "XML SIFEN", None, nombre_adjunto)
    finally:
        con.close()


@app.get("/facturas-imagen/{nombre}", dependencies=[Perm("lectura")])
def factura_imagen(nombre: str):
    from contabilidad import adjuntos as adjuntos_mod
    nombre = os.path.basename(nombre)
    con = db()
    try:
        r = adjuntos_mod.leer(con, nombre)
        # la carpeta vieja data/facturas/ es una sola para todas las empresas:
        # solo se sirve un archivo de ahí si una factura de ESTA empresa lo usa
        propio = r is None and con.execute(
            "SELECT 1 FROM factura WHERE imagen = ? LIMIT 1", (nombre,)).fetchone() is not None
    finally:
        con.close()
    if r is None:
        if not propio:
            raise HTTPException(404, "Imagen no encontrada")
        # instalaciones viejas: archivos que quedaron en data/facturas/ antes de
        # guardarse en la base. Solo imágenes/PDF, nunca algo que el navegador ejecute.
        tipo = adjuntos_mod.TIPOS.get(".jpg" if nombre.lower().endswith(".jpeg")
                                      else os.path.splitext(nombre)[1].lower())
        p = FACTURAS_DIR / nombre
        if not tipo or not p.is_file():
            raise HTTPException(404, "Imagen no encontrada")
        r = (p.read_bytes(), tipo)
    datos, tipo = r
    cab = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"}
    if tipo != "application/pdf":       # el visor de PDF de Chrome no anda en sandbox
        cab["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return Response(datos, media_type=tipo, headers=cab)


# ---------- notas de crédito / débito ----------
class NotaIn(BaseModel):
    clase: str                      # NC / ND
    tipo: str                       # COMPRA / VENTA
    tercero_id: int
    numero: str
    fecha: str
    items: list[ItemIn]
    factura_id: Optional[int] = None
    motivo: str = "AJUSTE"
    timbrado: Optional[str] = None
    cuenta: Optional[str] = None
    emitir_de: bool = False


@app.get("/notas", dependencies=[Perm("lectura")])
def listar_notas(tipo: Optional[str] = None, clase: Optional[str] = None,
                 desde: Optional[str] = None, hasta: Optional[str] = None, orden: str = "asc"):
    con = db()
    try:
        return notas_mod.listar(con, tipo, clase, desde, hasta, orden=orden)
    finally:
        con.close()


@app.get("/notas/{nota_id}", dependencies=[Perm("lectura")])
def ver_nota(nota_id: int):
    con = db()
    try:
        return notas_mod.obtener(con, nota_id)
    except ErrorNota as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.post("/notas", status_code=201, dependencies=[Perm("cartera.documento")])
def crear_nota(n: NotaIn):
    con = db()
    try:
        nid = notas_mod.registrar(
            con, n.clase, n.tipo, n.tercero_id, n.numero, n.fecha,
            [Item(**i.model_dump()) for i in n.items],
            factura_id=n.factura_id, motivo=n.motivo, timbrado=n.timbrado,
            cuenta=n.cuenta, emitir_de=n.emitir_de)
        return notas_mod.obtener(con, nid)
    except ErrorNota as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/notas/{nota_id}/anular", dependencies=[Perm("cartera.documento")])
def anular_nota(nota_id: int, fecha: Optional[str] = None):
    con = db()
    try:
        notas_mod.anular(con, nota_id, fecha)
        return {"ok": True}
    except ErrorNota as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# ---------- importación masiva / migración ----------
_IMPORT_TIPOS = {
    "plan-cuentas": importar_mod.importar_plan_cuentas,
    "terceros": importar_mod.importar_terceros,
    "asientos": importar_mod.importar_asientos,
    "facturas": importar_mod.importar_facturas,
    "saldos-iniciales": None,   # necesita fecha
}


@app.get("/importar/plantillas", dependencies=[Perm("lectura")])
def importar_plantillas():
    return {k: "\n".join(v) for k, v in importar_mod.PLANTILLAS.items()}


@app.get("/importar/{tipo}/plantilla.csv", dependencies=[Perm("lectura")])
def importar_plantilla(tipo: str):
    from fastapi.responses import Response
    filas = importar_mod.PLANTILLAS.get(tipo)
    if not filas:
        raise HTTPException(404, "Plantilla desconocida")
    return Response("\r\n".join(filas), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{tipo}.csv"'})


@app.post("/importar/{tipo}", dependencies=[Perm("*")])
async def importar_archivo(tipo: str, archivo: UploadFile = File(...),
                           fecha: Optional[str] = None):
    if tipo not in _IMPORT_TIPOS:
        raise HTTPException(404, f"Tipo desconocido. Opciones: {list(_IMPORT_TIPOS)}")
    data = await _leer_subida(archivo, 20)
    nombre = (archivo.filename or "").lower()
    try:
        filas = (importar_mod.leer_xlsx(data) if nombre.endswith((".xlsx", ".xlsm"))
                 else importar_mod.leer_csv(data))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"No se pudo leer el archivo: {e}")
    if not filas:
        raise HTTPException(400, "El archivo no tiene filas")
    con = db()
    try:
        if tipo == "saldos-iniciales":
            if not fecha:
                raise HTTPException(400, "Indique la fecha de apertura (parámetro 'fecha')")
            return importar_mod.importar_saldos_iniciales(con, fecha, filas)
        return _IMPORT_TIPOS[tipo](con, filas)
    except ErrorImportacion as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# ---------- exportación a Excel ----------
@app.get("/export/{informe}.xlsx", dependencies=[Perm("lectura")])
def exportar_xlsx(informe: str, desde: Optional[str] = None, hasta: Optional[str] = None):
    from fastapi.responses import Response
    from contabilidad import export_excel
    if informe not in export_excel.DISPONIBLES:
        raise HTTPException(404, f"Informe desconocido. Opciones: {list(export_excel.DISPONIBLES)}")
    fn, titulo = export_excel.DISPONIBLES[informe]
    con = db()
    try:
        data = fn(con, desde, hasta)
        archivo = export_excel.nombre_archivo(con, informe)
    finally:
        con.close()
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{archivo}"'})


# ---------- RUC / padrón / facturación electrónica ----------
@app.get("/ruc/{numero}", dependencies=[Perm("lectura")])
def validar_ruc(numero: str, online: bool = True):
    """Valida el DV y trae la razón social del padrón (caché local + consulta online)."""
    from contabilidad import padron as padron_mod
    base = re.sub(r"\D", "", numero.split("-")[0])
    valido = ruc.es_valido(numero) if "-" in numero else bool(base)
    con = db_control()
    try:
        info = padron_mod.consultar(con, base, online=online)
    finally:
        con.close()
    return {"consulta": numero, "valido": valido,
            "ruc_completo": info["ruc_completo"], **info}


@app.get("/padron/buscar", dependencies=[Perm("lectura")])
def padron_buscar(q: str):
    from contabilidad import padron as padron_mod
    con = db_control()
    try:
        if q.strip().isdigit():
            r = padron_mod.consultar(con, q)
            return {"por": "ruc", "resultados": [r] if r.get("nombre") else []}
        return {"por": "nombre", "resultados": padron_mod.buscar_por_nombre(con, q)}
    finally:
        con.close()


@app.post("/padron/importar", dependencies=[Perm("*")])
async def padron_importar(archivos: list[UploadFile] = File(...)):
    """Carga uno o más rucN.zip del padrón oficial de la DNIT."""
    from contabilidad import padron as padron_mod
    datos = [await _leer_subida(a, 100) for a in archivos]   # rucN.zip de la DNIT: pocos MB
    con = db_control()
    try:
        return padron_mod.importar_padron(con, datos)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"No se pudo importar: {e}")
    finally:
        con.close()


@app.post("/padron/descargar", dependencies=[Perm("*")])
def padron_descargar(digitos: str = ""):
    """Descarga el padrón desde la DNIT y lo importa. `digitos`='' = los 10 archivos."""
    from contabilidad import padron as padron_mod
    ds = [int(c) for c in re.sub(r"\D", "", digitos)] or list(range(10))
    con = db_control()
    try:
        total = {"importados": 0, "total_padron": 0}
        for d in ds:
            r = padron_mod.importar_padron(con, [padron_mod.descargar_zip_dnit(d)])
            total["importados"] += r["importados"]
            total["total_padron"] = r["total_padron"]
        return total
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"No se pudo descargar de la DNIT: {e}")
    finally:
        con.close()


class ItemDE(BaseModel):
    descripcion: str
    precio_unitario: float
    cantidad: float = 1
    codigo: Optional[str] = None
    iva: Optional[float] = None


class EmitirDEIn(BaseModel):
    cartera_documento_id: Optional[int] = None
    items: Optional[list[ItemDE]] = None
    tipo_de: str = "01"
    ruc_receptor: Optional[str] = None
    nombre_receptor: Optional[str] = None
    fecha_emision: Optional[str] = None
    transmitir: bool = False
    vendedor: Optional[dict] = None        # autofactura (04): nombre, ci, direccion, tipo_id…
    remision: Optional[dict] = None        # nota de remisión (07): transporte, entrega, vehículo, chofer


@app.get("/facturacion-electronica", dependencies=[Perm("lectura")])
def listar_de(estado: Optional[str] = None):
    con = db()
    try:
        return fe.listar(con, estado)
    finally:
        con.close()


@app.post("/facturacion-electronica/emitir", status_code=201, dependencies=[Perm("de.emitir")])
def emitir_de(data: EmitirDEIn):
    con = db()
    try:
        items = [i.model_dump(exclude_none=True) for i in data.items] if data.items else None
        if data.cartera_documento_id:
            de_id = fe.emitir_desde_documento(con, data.cartera_documento_id,
                                              items=items, tipo_de=data.tipo_de)
        elif items:
            de_id = fe.emitir(con, items=items, tipo_de=data.tipo_de,
                              ruc_receptor=data.ruc_receptor, nombre_receptor=data.nombre_receptor,
                              fecha_emision=data.fecha_emision, vendedor=data.vendedor,
                              remision=data.remision)
        else:
            raise HTTPException(400, "Indique cartera_documento_id o items")
        if data.transmitir:
            try:
                fe.transmitir(con, de_id)
            except fe.DEPendiente:
                pass        # queda pendiente; el KuDE lo muestra así
        return fe.kude(con, de_id)
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/facturacion-electronica/certificado", dependencies=[Perm("lectura")])
def certificado_fe():
    con = db()
    try:
        r = fe.estado_certificado()
        try:
            r["faltan_emisor"] = fe.faltantes_sifen(fe.emisor_config(con))
        except ErrorFE as e:
            r["faltan_emisor"] = [str(e)]
        return r
    finally:
        con.close()


@app.get("/facturacion-electronica/pendientes", dependencies=[Perm("lectura")])
def de_pendientes():
    con = db()
    try:
        return fe.pendientes(con)
    finally:
        con.close()


@app.post("/facturacion-electronica/reintentar", dependencies=[Perm("de.transmitir")])
def de_reintentar():
    con = db()
    try:
        return fe.reintentar_pendientes(con, usuario=USUARIO_ACTUAL.get() or "sistema")
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/facturacion-electronica/{de_id}/consultar", dependencies=[Perm("de.transmitir")])
def de_consultar(de_id: int):
    con = db()
    try:
        return fe.consultar(con, de_id, usuario=USUARIO_ACTUAL.get() or "sistema")
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/facturacion-electronica/{de_id}", dependencies=[Perm("lectura")])
def ver_de(de_id: int):
    con = db()
    try:
        return fe.kude(con, de_id)
    except ErrorFE as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.get("/facturacion-electronica/{de_id}/xml", response_class=PlainTextResponse, dependencies=[Perm("lectura")])
def ver_de_xml(de_id: int):
    con = db()
    try:
        row = con.execute("SELECT xml FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "DE no encontrado")
        return PlainTextResponse(row["xml"], media_type="application/xml")
    finally:
        con.close()


@app.get("/facturacion-electronica/{de_id}/kude", response_class=HTMLResponse, dependencies=[Perm("lectura")])
def ver_de_kude(de_id: int):
    con = db()
    try:
        return HTMLResponse(fe.kude_html(con, de_id))
    except ErrorFE as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.post("/facturacion-electronica/{de_id}/firmar", dependencies=[Perm("de.transmitir")])
def firmar_de(de_id: int):
    con = db()
    try:
        return fe.firmar(con, de_id)
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/facturacion-electronica/{de_id}/transmitir", dependencies=[Perm("de.transmitir")])
def transmitir_de(de_id: int):
    con = db()
    try:
        return fe.transmitir(con, de_id)
    except fe.DEPendiente as e:
        return {"de_id": de_id, "estado": "PENDIENTE", "mensaje": str(e)}
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/facturacion-electronica/inutilizar", dependencies=[Perm("de.cancelar")])
def inutilizar_de(tipo_de: str, desde: int, hasta: int, motivo: str):
    con = db()
    try:
        return fe.inutilizar(con, tipo_de, desde, hasta, motivo)
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# ---------- documentos electrónicos RECIBIDOS (XML de proveedores) ----------
class DERecibidoIn(BaseModel):
    xml: str


class DERecibidoCompraIn(BaseModel):
    cuenta: Optional[str] = None


class DEEventoIn(BaseModel):
    tipo: str
    motivo: str = ""
    fecha_recepcion: Optional[str] = None
    total: bool = True


def _quien(request: Request) -> str:
    u = getattr(request.state, "usuario", None)
    return (u or {}).get("usuario") or "sistema"


@app.get("/de-recibidos", dependencies=[Perm("lectura")])
def listar_de_recibidos():
    from contabilidad import de_recibidos
    con = db()
    try:
        return de_recibidos.listar(con)
    finally:
        con.close()


@app.post("/de-recibidos", status_code=201, dependencies=[Perm("cartera.documento")])
def importar_de_recibido(data: DERecibidoIn, request: Request):
    from contabilidad import de_recibidos
    if len(data.xml) > 2_000_000:
        raise HTTPException(413, "El XML es demasiado grande")
    con = db()
    try:
        return de_recibidos.importar_xml(con, data.xml, _quien(request))
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/de-recibidos/{rid}/xml", response_class=PlainTextResponse, dependencies=[Perm("lectura")])
def xml_de_recibido(rid: int):
    con = db()
    try:
        r = con.execute("SELECT xml FROM de_recibido WHERE id = ?", (rid,)).fetchone()
        if r is None:
            raise HTTPException(404, "No existe")
        return PlainTextResponse(r["xml"], media_type="application/xml")
    finally:
        con.close()


@app.post("/de-recibidos/{rid}/compra", status_code=201, dependencies=[Perm("cartera.documento")])
def compra_de_recibido(rid: int, data: DERecibidoCompraIn, request: Request):
    from contabilidad import de_recibidos
    from contabilidad.facturas import ErrorFactura
    con = db()
    try:
        return de_recibidos.registrar_compra(con, rid, cuenta=data.cuenta, usuario=_quien(request))
    except (ErrorFE, ErrorFactura) as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/de-recibidos/{rid}/verificar", dependencies=[Perm("cartera.documento")])
def verificar_de_recibido(rid: int, request: Request):
    from contabilidad import de_recibidos
    con = db()
    try:
        return de_recibidos.verificar(con, rid, usuario=_quien(request))
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/de-recibidos/{rid}/evento", dependencies=[Perm("de.transmitir")])
def evento_de_recibido(rid: int, data: DEEventoIn, request: Request):
    from contabilidad import de_recibidos
    con = db()
    try:
        return de_recibidos.enviar_evento(con, rid, data.tipo, motivo=data.motivo,
                                          fecha_recepcion=data.fecha_recepcion, total=data.total,
                                          usuario=_quien(request))
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


class MarangatuConsultaIn(BaseModel):
    csv: str


class MarangatuComprasIn(BaseModel):
    csv: str
    claves: list[str]
    cuenta: Optional[str] = None


def _csv_consulta(texto: str) -> str:
    if len(texto) > 5_000_000:
        raise HTTPException(413, "El archivo es demasiado grande: bajalo por mes")
    return texto


@app.post("/marangatu-consulta/conciliar", dependencies=[Perm("lectura")])
def marangatu_consulta_conciliar(data: MarangatuConsultaIn):
    """Cruza el CSV "Consulta de Comprobantes Electrónicos" de Marangatú con lo
    registrado. No escribe nada."""
    from contabilidad import marangatu_consulta as mc
    con = db()
    try:
        return mc.conciliar(con, _csv_consulta(data.csv))
    except mc.ErrorConsulta as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/marangatu-consulta/compras", status_code=201, dependencies=[Perm("cartera.documento")])
def marangatu_consulta_compras(data: MarangatuComprasIn, request: Request):
    from contabilidad import marangatu_consulta as mc
    from contabilidad.facturas import ErrorFactura
    con = db()
    try:
        return mc.registrar_compras(con, _csv_consulta(data.csv), data.claves[:500],
                                    cuenta=data.cuenta, usuario=_quien(request))
    except (mc.ErrorConsulta, ErrorFactura) as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/facturacion-electronica/{de_id}/cancelar", dependencies=[Perm("de.cancelar")])
def cancelar_de(de_id: int, motivo: str):
    con = db()
    try:
        return {"ok": True, **fe.cancelar(con, de_id, motivo)}
    except ErrorFE as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# ---------- integraciones ----------
class IntegracionIn(BaseModel):
    slug: str
    tipo: str
    nombre: str
    config: Optional[dict] = None


@app.get("/integraciones", dependencies=[Perm("lectura")])
def listar_integraciones():
    con = db()
    try:
        return integ.listar_integraciones(con)
    finally:
        con.close()


@app.post("/integraciones", status_code=201, dependencies=[Perm("*")])
def crear_integracion(i: IntegracionIn):
    con = db()
    try:
        return integ.crear_integracion(con, i.slug, i.tipo, i.nombre, config_json=i.config)
    except ErrorIntegracion as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/integraciones/{slug}/webhook", status_code=202, dependencies=[Perm("*")])
def webhook(slug: str, evento: dict, x_api_key: str = Header(...)):
    con = db()
    try:
        integ.autenticar(con, slug, x_api_key)
        ext = str(evento.get("id") or evento.get("external_id") or "")
        if not ext:
            raise HTTPException(400, "El evento necesita un 'id' (external_id)")
        r = integ.registrar_evento(con, slug, ext, evento.get("tipo", "venta"),
                                   evento.get("payload", evento))
        if not r["duplicado"]:
            integ.procesar_pendientes(con, slug)
        return {"external_id": ext, **r}
    except ErrorIntegracion as e:
        raise HTTPException(401 if "key" in str(e).lower() else 400, str(e))
    finally:
        con.close()


@app.get("/integraciones/{slug}/eventos", dependencies=[Perm("lectura")])
def listar_eventos(slug: str, estado: Optional[str] = None):
    con = db()
    try:
        return integ.listar_eventos(con, slug, estado)
    finally:
        con.close()


@app.post("/integraciones/{slug}/procesar", dependencies=[Perm("*")])
def procesar_integracion(slug: str):
    con = db()
    try:
        return integ.procesar_pendientes(con, slug)
    finally:
        con.close()


# ---------- seguridad: autenticación y usuarios ----------
class LoginIn(BaseModel):
    usuario: str
    clave: str
    codigo_totp: Optional[str] = None


class UsuarioIn(BaseModel):
    usuario: str
    nombre: str
    clave: str
    rol: str = "AUDITOR"
    email: Optional[str] = None


@app.get("/auth/necesita-setup")
def auth_necesita_setup():
    con = db_control()
    try:
        return {"setup": seguridad.necesita_setup(con),
                "pide_codigo": bool(_codigo_setup())}
    finally:
        con.close()


def _codigo_setup() -> str:
    """ARANDUKA_SETUP_TOKEN: si está definido, crear el primer ADMIN exige
    conocerlo. Sin esto, el primero que llegaba a un despliegue nuevo (base
    vacía) se quedaba con el administrador de todo el estudio."""
    return os.environ.get("ARANDUKA_SETUP_TOKEN", "").strip()


class SetupIn(BaseModel):
    usuario: str
    nombre: str
    clave: str
    codigo_setup: Optional[str] = None


@app.post("/auth/setup", status_code=201)
def auth_setup(d: SetupIn):
    """Crea el primer administrador. Solo disponible si aún no hay ningún usuario."""
    esperado = _codigo_setup()
    if esperado and not hmac.compare_digest((d.codigo_setup or "").strip().encode(),
                                            esperado.encode()):
        raise HTTPException(403, "Código de instalación incorrecto")
    con = db_control()
    try:
        seguridad.crear_primer_admin(con, d.usuario, d.nombre, d.clave)
        return seguridad.login(con, d.usuario, d.clave)
    except seguridad.ErrorSeguridad as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/auth/login", dependencies=[LimiteIP("login", 30, 300)])
def auth_login(d: LoginIn, request: Request):
    con = db_control()
    try:
        return seguridad.login(con, d.usuario, d.clave, codigo_totp=d.codigo_totp,
                               ip=_ip_cliente(request))
    except seguridad.ErrorMFARequerido as e:
        # 'mfa_requerido' va como campo aparte, no adentro de 'detail': el
        # front (humanizeError) espera que 'detail' sea siempre un string.
        return JSONResponse({"detail": str(e), "mfa_requerido": True}, status_code=401)
    except seguridad.ErrorSeguridad as e:
        codigo = 429 if "Demasiados intentos" in str(e) else 401
        raise HTTPException(codigo, str(e))
    finally:
        con.close()


class MFACodigoIn(BaseModel):
    codigo: str


@app.post("/auth/mfa/iniciar", dependencies=[Perm("lectura")])
def auth_mfa_iniciar(request: Request):
    """Autoservicio: genera un secreto TOTP nuevo (pendiente de confirmar) y
    el QR para escanearlo con la app de autenticación."""
    usr = getattr(request.state, "usuario", None)
    if usr is None:
        raise HTTPException(400, "La seguridad de acceso está desactivada")
    con = db_control()
    try:
        return seguridad.mfa_generar_secreto(con, usr["usuario_id"])
    except seguridad.ErrorSeguridad as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/auth/mfa/confirmar", dependencies=[Perm("lectura")])
def auth_mfa_confirmar(d: MFACodigoIn, request: Request):
    usr = getattr(request.state, "usuario", None)
    if usr is None:
        raise HTTPException(400, "La seguridad de acceso está desactivada")
    con = db_control()
    try:
        seguridad.mfa_confirmar(con, usr["usuario_id"], d.codigo, actor=usr["usuario"])
        return {"ok": True}
    except seguridad.ErrorSeguridad as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/auth/mfa/desactivar", dependencies=[Perm("lectura"), LimiteIP("mfa", 10, 300)])
def auth_mfa_desactivar(d: MFACodigoIn, request: Request):
    """Autoservicio: el propio usuario apaga su segundo factor, con un código de la app."""
    usr = getattr(request.state, "usuario", None)
    if usr is None:
        raise HTTPException(400, "La seguridad de acceso está desactivada")
    con = db_control()
    try:
        seguridad.mfa_desactivar(con, usr["usuario_id"], actor=usr["usuario"],
                                 codigo=d.codigo, exigir_codigo=True)
        return {"ok": True}
    except seguridad.ErrorSeguridad as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.put("/usuarios/{usuario_id}/mfa", dependencies=[Perm("*")])
def usuarios_mfa_forzar(usuario_id: int, request: Request):
    """Un ADMIN apaga el MFA de otro usuario (recuperación por dispositivo
    perdido: la persona vuelve a entrar solo con contraseña y puede re-activarlo)."""
    usr = getattr(request.state, "usuario", None)
    actor = usr["usuario"] if usr else "sistema"
    con = db_control()
    try:
        seguridad.mfa_desactivar(con, usuario_id, actor=actor)
        return {"ok": True}
    finally:
        con.close()


@app.get("/auth/me", dependencies=[Perm("lectura")])
def auth_me(authorization: str = Header("")):
    con = db_control()
    try:
        token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
        return seguridad.usuario_de_token(con, token)
    except seguridad.ErrorSeguridad as e:
        raise HTTPException(401, str(e))
    finally:
        con.close()


@app.post("/auth/logout", dependencies=[Perm("lectura")])
def auth_logout(authorization: str = Header("")):
    con = db_control()
    try:
        token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
        seguridad.logout(con, token)
        return {"ok": True}
    finally:
        con.close()


@app.get("/roles", dependencies=[Perm("*")])
def listar_roles():
    return {rol: sorted(perms) for rol, perms in seguridad.ROLES.items()}


@app.get("/usuarios", dependencies=[Perm("*")])
def listar_usuarios():
    con = db_control()
    try:
        return seguridad.listar_usuarios(con)
    finally:
        con.close()


@app.post("/usuarios", status_code=201, dependencies=[Perm("*")])
def crear_usuario(u: UsuarioIn):
    con = db_control()
    try:
        uid = seguridad.crear_usuario(con, u.usuario, u.nombre, u.clave, u.rol, u.email)
        return {"id": uid, "usuario": u.usuario, "rol": u.rol.upper()}
    except seguridad.ErrorSeguridad as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.put("/usuarios/{usuario_id}/rol", dependencies=[Perm("*")])
def cambiar_rol(usuario_id: int, rol: str):
    con = db_control()
    try:
        seguridad.cambiar_rol(con, usuario_id, rol)
        return {"ok": True}
    except seguridad.ErrorSeguridad as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.put("/usuarios/{usuario_id}/activo", dependencies=[Perm("*")])
def activar_usuario(usuario_id: int, activo: bool):
    con = db_control()
    try:
        seguridad.activar(con, usuario_id, activo)
        return {"ok": True}
    finally:
        con.close()


class ClaveIn(BaseModel):
    clave: str


@app.put("/usuarios/{usuario_id}/clave", dependencies=[Perm("*")])
def resetear_clave(usuario_id: int, c: ClaveIn):
    if len(c.clave) < 8:
        raise HTTPException(400, "La contraseña debe tener al menos 8 caracteres")
    con = db_control()
    try:
        seguridad.cambiar_clave(con, usuario_id, c.clave)
        return {"ok": True}
    finally:
        con.close()


# ---------- auditoría ----------
@app.get("/auditoria", dependencies=[Perm("*")])
def ver_auditoria(entidad: Optional[str] = None, usuario: Optional[str] = None,
                  accion: Optional[str] = None, limite: int = 200):
    con = db()
    try:
        return seguridad.consultar_auditoria(con, entidad=entidad, usuario=usuario,
                                             accion=accion, limite=limite)
    finally:
        con.close()


@app.get("/auditoria/verificar", dependencies=[Perm("*")])
def verificar_auditoria():
    con = db()
    try:
        return seguridad.verificar_auditoria(con)
    finally:
        con.close()


# ---------- backups ----------
@app.get("/backups", dependencies=[Perm("lectura")])
def listar_backups():
    return backups.listar_backups()


@app.post("/backups", status_code=201, dependencies=[Perm("*")])
def crear_backup(comprimir: bool = True, etiqueta: Optional[str] = None):
    try:
        return backups.crear_backup(comprimir=comprimir, etiqueta=etiqueta)
    except backups.ErrorBackup as e:
        raise HTTPException(400, str(e))


# ---------- vacaciones y liquidación final ----------
class VacacionesIn(BaseModel):
    fecha_desde: str
    fecha_hasta: str
    fecha_pago: str
    dias: Optional[float] = None


class LiquidacionIn(BaseModel):
    fecha_egreso: str
    motivo: str
    con_justa_causa: bool = False
    preaviso_otorgado: bool = True
    dias_trabajados_mes: float = 30
    vacaciones_pendientes_dias: Optional[float] = None


@app.post("/empleados/{empleado_id}/vacaciones", status_code=201, dependencies=[Perm("nomina.contabilizar")])
def registrar_vacaciones(empleado_id: int, v: VacacionesIn):
    con = db()
    try:
        vid = liquidaciones.registrar_vacaciones(con, empleado_id, v.fecha_desde,
                                                 v.fecha_hasta, v.fecha_pago, dias=v.dias)
        return dict(con.execute("SELECT * FROM vacaciones WHERE id = ?", (vid,)).fetchone())
    except ErrorLiquidacion as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/empleados/{empleado_id}/liquidacion", status_code=201, dependencies=[Perm("nomina.contabilizar")])
def calcular_liquidacion(empleado_id: int, l: LiquidacionIn):
    con = db()
    try:
        lid = liquidaciones.calcular_liquidacion(
            con, empleado_id, l.fecha_egreso, l.motivo,
            con_justa_causa=l.con_justa_causa, preaviso_otorgado=l.preaviso_otorgado,
            dias_trabajados_mes=l.dias_trabajados_mes,
            vacaciones_pendientes_dias=l.vacaciones_pendientes_dias)
        return liquidaciones.recibo_liquidacion(con, lid)
    except ErrorLiquidacion as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/liquidaciones/{liquidacion_id}/recibo", dependencies=[Perm("lectura")])
def recibo_liquidacion(liquidacion_id: int):
    con = db()
    try:
        return liquidaciones.recibo_liquidacion(con, liquidacion_id)
    except ErrorLiquidacion as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.post("/liquidaciones/{liquidacion_id}/contabilizar", dependencies=[Perm("nomina.contabilizar")])
def contabilizar_liquidacion(liquidacion_id: int, fecha: Optional[str] = None):
    con = db()
    try:
        return {"asiento_id": liquidaciones.contabilizar_liquidacion(con, liquidacion_id, fecha)}
    except ErrorLiquidacion as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/empleados/{empleado_id}/irp-anual", dependencies=[Perm("lectura")])
def irp_anual(empleado_id: int, anio: int, gastos_deducibles: float = 0):
    con = db()
    try:
        return liquidaciones.liquidacion_irp_anual(con, empleado_id, anio,
                                                   gastos_deducibles=gastos_deducibles)
    except ErrorLiquidacion as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/anticipos/{anio}", dependencies=[Perm("lectura")])
def anticipos_listar(anio: int, tipo: Optional[str] = None):
    from contabilidad import anticipos as ant
    con = db()
    try:
        return ant.listar(con, anio, tipo)
    finally:
        con.close()


@app.get("/anticipos/{anio}/mora", dependencies=[Perm("lectura")])
def anticipos_mora(anio: int, tipo: Optional[str] = None, a_fecha: Optional[str] = None):
    from contabilidad import anticipos as ant
    con = db()
    try:
        return ant.mora(con, anio, tipo, a_fecha)
    finally:
        con.close()


@app.post("/anticipos/{anio}/plan", dependencies=[Perm("asiento.crear")])
def anticipos_plan(anio: int, tipo: str = "IRE", impuesto_anterior: Optional[float] = None):
    from contabilidad import anticipos as ant
    con = db()
    try:
        return ant.plan(con, anio, tipo, impuesto_anterior=impuesto_anterior)
    except ant.ErrorAnticipo as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/anticipos/{anticipo_id}/pagar", dependencies=[Perm("asiento.crear")])
def anticipos_pagar(anticipo_id: int, fecha: str, cuenta_tesoreria: str = "5720"):
    from contabilidad import anticipos as ant
    con = db()
    try:
        return ant.pagar(con, anticipo_id, fecha, cuenta_tesoreria=cuenta_tesoreria)
    except ant.ErrorAnticipo as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/ire/{anio}", dependencies=[Perm("lectura")])
def ire_contribuyente(anio: int,
                      ajustes_no_deducibles: float = 0.0,
                      ingresos_no_gravados: float = 0.0,
                      anticipos: Optional[float] = None,
                      retenciones_sufridas: Optional[float] = None,
                      percepciones: float = 0.0,
                      saldo_favor_anterior: float = 0.0,
                      regimen: str = "ire_general"):
    """Liquidación anual de IRE del cliente persona jurídica (formulario 500)."""
    con = db()
    try:
        return liquidaciones.liquidacion_ire(
            con, anio, ajustes_no_deducibles=ajustes_no_deducibles,
            ingresos_no_gravados=ingresos_no_gravados, anticipos=anticipos,
            retenciones_sufridas=retenciones_sufridas, percepciones=percepciones,
            saldo_favor_anterior=saldo_favor_anterior, regimen=regimen)
    finally:
        con.close()


@app.post("/ire/{anio}/confirmar", dependencies=[Perm("asiento.crear")])
def ire_confirmar(anio: int,
                  ajustes_no_deducibles: float = 0.0,
                  ingresos_no_gravados: float = 0.0,
                  anticipos: Optional[float] = None,
                  retenciones_sufridas: Optional[float] = None,
                  percepciones: float = 0.0,
                  saldo_favor_anterior: float = 0.0,
                  regimen: str = "ire_general"):
    con = db()
    try:
        return liquidaciones.confirmar_ire(
            con, anio, ajustes_no_deducibles=ajustes_no_deducibles,
            ingresos_no_gravados=ingresos_no_gravados, anticipos=anticipos,
            retenciones_sufridas=retenciones_sufridas, percepciones=percepciones,
            saldo_favor_anterior=saldo_favor_anterior, regimen=regimen)
    except ErrorLiquidacion as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/ire/{anio}/reabrir", dependencies=[Perm("asiento.crear")])
def ire_reabrir(anio: int, forzar: bool = False):
    con = db()
    try:
        liquidaciones.reabrir_ire(con, anio, forzar=forzar)
        return {"ok": True}
    except ErrorLiquidacion as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/irp/{anio}", dependencies=[Perm("lectura")])
def irp_contribuyente(anio: int,
                      ingresos_trabajo: Optional[float] = None,
                      ingresos_capital: float = 0.0,
                      gastos_deducibles: Optional[float] = None,
                      aporte_ips: float = 0.0,
                      anticipos: Optional[float] = None,
                      retenciones_sufridas: Optional[float] = None):
    """Liquidación anual de IRP del cliente persona física (formulario 515)."""
    con = db()
    try:
        return liquidaciones.liquidacion_irp_contribuyente(
            con, anio, ingresos_trabajo=ingresos_trabajo, ingresos_capital=ingresos_capital,
            gastos_deducibles=gastos_deducibles, aporte_ips=aporte_ips,
            anticipos=anticipos, retenciones_sufridas=retenciones_sufridas)
    finally:
        con.close()


@app.get("/irp/{anio}/ddjj", dependencies=[Perm("lectura")])
def irp_ddjj(anio: int, aporte_ips: float = 0.0):
    """DDJJ informativa del IRP (form. 515): liquidación + detalle por cuenta + familiares."""
    con = db()
    try:
        return liquidaciones.ddjj_irp(con, anio, aporte_ips=aporte_ips)
    finally:
        con.close()


class FamiliarIn(BaseModel):
    nombre: str
    parentesco: str
    ci: Optional[str] = None
    nacimiento: Optional[str] = None
    desde: Optional[str] = None
    hasta: Optional[str] = None


@app.get("/familiares", dependencies=[Perm("lectura")])
def familiares_listar():
    con = db()
    try:
        return liquidaciones.familiares_cargo(con)
    finally:
        con.close()


@app.post("/familiares", status_code=201, dependencies=[Perm("asiento.crear")])
def familiares_crear(f: FamiliarIn):
    con = db()
    try:
        return liquidaciones.familiar_agregar(con, f.nombre, f.parentesco, ci=f.ci,
                                              nacimiento=f.nacimiento, desde=f.desde, hasta=f.hasta)
    finally:
        con.close()


@app.delete("/familiares/{familiar_id}", dependencies=[Perm("asiento.crear")])
def familiares_eliminar(familiar_id: int):
    con = db()
    try:
        liquidaciones.familiar_eliminar(con, familiar_id)
        return {"ok": True}
    finally:
        con.close()


# ---------- centros de costo ----------
class CentroIn(BaseModel):
    codigo: str
    nombre: str


@app.get("/centros", dependencies=[Perm("lectura")])
def listar_centros(todos: bool = False):
    con = db()
    try:
        return centros.listar(con, solo_activos=not todos)
    finally:
        con.close()


@app.post("/centros", status_code=201, dependencies=[Perm("cuenta.crear")])
def crear_centro(c: CentroIn):
    con = db()
    try:
        centros.crear(con, c.codigo, c.nombre)
        return {"codigo": c.codigo}
    except ErrorCentro as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/centros/resultado", dependencies=[Perm("lectura")])
def resultado_centros(desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return centros.resultado_por_centro(con, desde, hasta)
    finally:
        con.close()


@app.get("/centros/mensual", dependencies=[Perm("lectura")])
def centros_mensual(anio: int):
    con = db()
    try:
        return centros.resultado_mensual(con, anio)
    finally:
        con.close()


@app.get("/centros/comparativo", dependencies=[Perm("lectura")])
def centros_comparativo(anio: int, hasta_mes: int = 12):
    con = db()
    try:
        return centros.comparativo(con, anio, hasta_mes)
    except ErrorCentro as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/centros/presupuesto", dependencies=[Perm("lectura")])
def centros_presupuesto(anio: int):
    con = db()
    try:
        return centros.presupuesto(con, anio)
    finally:
        con.close()


class PresupuestoIn(BaseModel):
    centro: str
    ingresos: float = 0
    gastos: float = 0
    periodo: Optional[str] = None     # 'AAAA-MM' para un mes...
    anio: Optional[int] = None        # ...o el año entero, repartido en 12


@app.put("/centros/presupuesto", dependencies=[Perm("cuenta.crear")])
def centros_fijar_presupuesto(p: PresupuestoIn):
    con = db()
    usuario = USUARIO_ACTUAL.get() or "sistema"
    try:
        if p.anio:
            centros.fijar_presupuesto_anual(con, p.centro, p.anio, ingresos=p.ingresos,
                                            gastos=p.gastos, usuario=usuario)
        elif p.periodo:
            centros.fijar_presupuesto(con, p.centro, p.periodo, ingresos=p.ingresos,
                                      gastos=p.gastos, usuario=usuario)
        else:
            raise HTTPException(400, "Indicá el período (AAAA-MM) o el año")
        return {"ok": True}
    except ErrorCentro as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/centros/{codigo}/activo", dependencies=[Perm("cuenta.crear")])
def centro_activo(codigo: str, activo: bool):
    con = db()
    try:
        centros.desactivar(con, codigo, activo, usuario=USUARIO_ACTUAL.get() or "sistema")
        return {"ok": True}
    except ErrorCentro as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/centros/{codigo}/detalle", dependencies=[Perm("lectura")])
def detalle_centro(codigo: str, desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return centros.detalle_centro(con, codigo, desde, hasta)
    finally:
        con.close()


# ---------- activos fijos ----------
class ActivoIn(BaseModel):
    nombre: str
    fecha_alta: str
    valor_alta: float
    vida_util_meses: int
    categoria: Optional[str] = None
    valor_residual: float = 0
    cuenta_activo: str = "2170"
    cuenta_dep_acum: str = "2800"
    cuenta_gasto: str = "6800"
    centro_costo: Optional[str] = None
    contrapartida: Optional[str] = None
    generar_asiento: bool = False
    metodo: str = "LINEAL"          # LINEAL | SALDO_DECRECIENTE | SUMA_DIGITOS


@app.get("/activos/cuadro", dependencies=[Perm("lectura")])
def activos_cuadro(valor_alta: float, vida_util_meses: int, valor_residual: float = 0,
                   metodo: str = "LINEAL"):
    try:
        return activos.cuadro_depreciacion(valor_alta, vida_util_meses,
                                           valor_residual=valor_residual, metodo=metodo)
    except ErrorActivo as e:
        raise HTTPException(400, str(e))


@app.get("/activos", dependencies=[Perm("lectura")])
def listar_activos(a_fecha: Optional[str] = None):
    con = db()
    try:
        return activos.libro_activos(con, a_fecha)
    finally:
        con.close()


@app.post("/activos", status_code=201, dependencies=[Perm("asiento.crear")])
def alta_activo(a: ActivoIn):
    con = db()
    try:
        aid = activos.alta_activo(con, a.nombre, a.fecha_alta, a.valor_alta, a.vida_util_meses,
                                  categoria=a.categoria, valor_residual=a.valor_residual,
                                  cuenta_activo=a.cuenta_activo, cuenta_dep_acum=a.cuenta_dep_acum,
                                  cuenta_gasto=a.cuenta_gasto, centro_costo=a.centro_costo,
                                  contrapartida=a.contrapartida, generar_asiento=a.generar_asiento,
                                  metodo=a.metodo)
        return {"id": aid}
    except ErrorActivo as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/activos/depreciar", dependencies=[Perm("asiento.crear")])
def depreciar(anio: int, mes: int, fecha: Optional[str] = None):
    con = db()
    try:
        return activos.depreciar_periodo(con, anio, mes, fecha)
    except ErrorActivo as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/activos/{activo_id}/baja", dependencies=[Perm("asiento.crear")])
def baja_activo(activo_id: int, fecha: str, valor_venta: float = 0):
    con = db()
    try:
        return activos.baja_activo(con, activo_id, fecha, valor_venta=valor_venta)
    except ErrorActivo as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/activos/{activo_id}/mejora", dependencies=[Perm("asiento.crear")])
def activo_mejora(activo_id: int, fecha: str, importe: float, contrapartida: str,
                  extender_vida_util_meses: int = 0):
    con = db()
    try:
        return activos.registrar_mejora(con, activo_id, fecha, importe,
                                        contrapartida=contrapartida,
                                        extender_vida_util_meses=extender_vida_util_meses)
    except ErrorActivo as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.put("/activos/{activo_id}/vida-util-fiscal", dependencies=[Perm("asiento.crear")])
def activo_vida_util_fiscal(activo_id: int, vida_util_fiscal_meses: Optional[int] = None):
    con = db()
    try:
        activos.fijar_vida_util_fiscal(con, activo_id, vida_util_fiscal_meses)
        return {"ok": True}
    except ErrorActivo as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/activos/reconciliacion-fiscal", dependencies=[Perm("lectura")])
def activos_reconciliacion_fiscal(anio: int):
    con = db()
    try:
        return activos.reconciliacion_fiscal(con, anio)
    finally:
        con.close()


# ---------- Marangatú (SET) ----------
@app.get("/marangatu/{periodo}", dependencies=[Perm("lectura")])
def marangatu_declaracion(periodo: str, saldo_favor_anterior: Optional[float] = None):
    con = db()
    try:
        return mg_mod.declaracion_mensual(con, periodo, saldo_favor_anterior)
    except ErrorMarangatu as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/marangatu/{periodo}/confirmar", dependencies=[Perm("cartera.documento")])
def marangatu_confirmar(periodo: str):
    con = db()
    try:
        return mg_mod.confirmar_declaracion(con, periodo, usuario=USUARIO_ACTUAL.get() or "sistema")
    except ErrorMarangatu as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/marangatu/{periodo}/reabrir", dependencies=[Perm("*")])
def marangatu_reabrir(periodo: str):
    con = db()
    try:
        return mg_mod.reabrir_periodo(con, periodo, usuario=USUARIO_ACTUAL.get() or "sistema")
    except ErrorMarangatu as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/marangatu/{periodo}/estado", dependencies=[Perm("lectura")])
def marangatu_estado(periodo: str):
    con = db()
    try:
        return mg_mod.obtener_declaracion(con, periodo)
    finally:
        con.close()


@app.get("/marangatu/{periodo}/libro-ventas", dependencies=[Perm("lectura")])
def marangatu_ventas(periodo: str):
    con = db()
    try:
        return mg_mod.libro_ventas(con, periodo)
    except ErrorMarangatu as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/marangatu/{periodo}/libro-compras", dependencies=[Perm("lectura")])
def marangatu_compras(periodo: str):
    con = db()
    try:
        return mg_mod.libro_compras(con, periodo)
    except ErrorMarangatu as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/marangatu/{periodo}/validar", dependencies=[Perm("lectura")])
def marangatu_validar(periodo: str):
    con = db()
    try:
        return mg_mod.validar(con, periodo)
    except ErrorMarangatu as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/marangatu/{periodo}/archivo/{libro}", response_class=PlainTextResponse, dependencies=[Perm("lectura")])
def marangatu_archivo(periodo: str, libro: str):
    from fastapi.responses import Response
    con = db()
    try:
        if libro not in ("ventas", "compras"):
            raise HTTPException(404, "libro debe ser 'ventas' o 'compras'")
        ficha = _ficha_fiscal_actual()
        if libro == "ventas":
            txt = mg_mod.archivo_ventas(con, periodo, ficha)
        else:
            txt = mg_mod.archivo_compras(con, periodo, ficha)
        xxxxx = "V0001" if libro == "ventas" else "C0001"
        nombre = mg_mod._nombre_archivo(con, periodo, xxxxx)
        return Response(txt, media_type="text/plain",
                        headers={"Content-Disposition":
                                 f'attachment; filename="{nombre}.txt"'})
    except ErrorMarangatu as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/marangatu/{periodo}/paquete.zip", dependencies=[Perm("lectura")])
def marangatu_paquete(periodo: str):
    from fastapi.responses import Response
    con = db()
    try:
        data = mg_mod.paquete_marangatu(con, periodo, _ficha_fiscal_actual())
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition":
                                 f'attachment; filename="marangatu_{periodo.replace("-", "")}.zip"'})
    except ErrorMarangatu as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# ---------- cierre contable ----------
@app.get("/cierre/{anio}", dependencies=[Perm("lectura")])
def get_cierre(anio: int):
    con = db()
    try:
        return cierre.estado_cierre(con, anio)
    except ErrorCierre as e:
        raise HTTPException(404, str(e))
    finally:
        con.close()


@app.post("/cierre/{anio}/regularizar", dependencies=[Perm("ejercicio.cerrar")])
def post_regularizar(anio: int, fecha: Optional[str] = None):
    con = db()
    try:
        return {"asiento_id": cierre.regularizar(con, anio, fecha)}
    except ErrorCierre as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/cierre/{anio}/cerrar", dependencies=[Perm("ejercicio.cerrar")])
def post_cerrar(anio: int, fecha: Optional[str] = None, forzar: bool = False):
    con = db()
    try:
        return cierre.cerrar_ejercicio(con, anio, fecha, forzar=forzar)
    except ErrorCierre as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/cierre/{anio}/reabrir", dependencies=[Perm("*")])
def post_reabrir(anio: int, forzar: bool = False):
    con = db()
    try:
        cierre.reabrir_ejercicio(con, anio, forzar=forzar)
        return {"ok": True}
    except ErrorCierre as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# Hechauka (F211/F221) se quitó de la API: la RG 90/2021 lo reemplazó por el
# Registro Electrónico de Comprobantes de Marangatú y derogó la RG 48/2014 desde
# el 1-ene-2022. El módulo contabilidad/hechauka.py queda por si algún "agente
# de información" residual todavía lo necesita, pero ya no se expone.


# ---------- libros fiscales ----------
@app.get("/libros/iva-ventas", dependencies=[Perm("lectura")])
def libro_iva_ventas(desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return libros_fiscales.libro_iva_ventas(con, desde, hasta)
    finally:
        con.close()


@app.get("/libros/iva-compras", dependencies=[Perm("lectura")])
def libro_iva_compras(desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return libros_fiscales.libro_iva_compras(con, desde, hasta)
    finally:
        con.close()


@app.get("/libros/resumen-iva", dependencies=[Perm("lectura")])
def resumen_iva(desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return libros_fiscales.resumen_iva(con, desde, hasta)
    finally:
        con.close()


@app.get("/libros/diario", dependencies=[Perm("lectura")])
def libro_diario(desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return libros_fiscales.libro_diario(con, desde, hasta)
    finally:
        con.close()


@app.get("/libros/flujo-caja", dependencies=[Perm("lectura")])
def flujo_caja(desde: Optional[str] = None, hasta: Optional[str] = None):
    con = db()
    try:
        return libros_fiscales.flujo_caja(con, desde, hasta)
    finally:
        con.close()


# ---------- interfaz web ----------
@app.get("/", include_in_schema=False)
def raiz():
    return RedirectResponse(url="/ui/")


if WEB_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=str(WEB_DIR), html=True), name="ui")


def _verificar_permisos_de_rutas() -> None:
    """Al importar el módulo: ninguna ruta puede quedar sin control de permiso.
    Si alguien agrega un endpoint y olvida el Depends(Perm(...)), la app no arranca."""
    from fastapi.routing import APIRoute

    def _abierta(p: str) -> bool:
        return p == "/" or any(p == a or p.startswith(a + "/") for a in _ABIERTAS + _SIN_DB)

    faltan = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or _abierta(route.path):
            continue
        deps = getattr(route.dependant, "dependencies", [])
        tiene = any(getattr(getattr(d, "call", None), "_aranduka_perm", None)
                    for d in deps)
        if not tiene:
            faltan.append(f"{sorted(route.methods - {'HEAD', 'OPTIONS'})} {route.path}")
    if faltan:
        raise RuntimeError(
            "Rutas sin Depends(Perm(...)) — agregá el permiso o metelas en _ABIERTAS:\n  "
            + "\n  ".join(faltan))


_verificar_permisos_de_rutas()
