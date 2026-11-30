"""Seguridad: usuarios, roles con segregación de funciones, sesiones y auditoría.

Roles predefinidos (principio: quien registra no autoriza pagos):

    ADMIN     todo
    CONTADOR  registra asientos, facturas, inventario y calcula/contabiliza nómina;
              NO aplica cobros/pagos ni paga nóminas
    TESORERO  aplica cobros/pagos, concilia bancos, paga nóminas, transmite DE;
              NO registra asientos ni facturas
    RRHH      gestiona empleados y calcula/contabiliza nómina
    AUDITOR   solo lectura

Contraseñas: PBKDF2-HMAC-SHA256 (biblioteca estándar). Sesiones: token opaco con
expiración. La cadena de hash de `auditoria` se verifica con `verificar_auditoria`.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

from .db import USUARIO_ACTUAL, auditar

PBKDF2_ITER = 200_000
SESION_HORAS = 8

# Bloqueo por fuerza bruta: tras N intentos fallidos del mismo usuario dentro de
# la ventana, el login queda bloqueado hasta que la ventana pase. Se apoya en la
# tabla `auditoria` (evento `login_fallido`), así no hace falta cambiar el esquema.
LOGIN_MAX_INTENTOS = 8
# tope por usuario sumando todas las IPs: frena el ataque repartido en muchas
# IPs sin que una sola IP alcance para dejar afuera a la dueña de la cuenta
LOGIN_MAX_INTENTOS_TOTAL = 50
LOGIN_VENTANA_MIN = 15

ROLES: dict[str, set[str]] = {
    "ADMIN": {"*"},
    "CONTADOR": {
        "lectura", "asiento.crear", "asiento.anular", "cuenta.crear",
        "cartera.documento", "inventario.entrada", "inventario.salida", "inventario.ajuste",
        "nomina.calcular", "nomina.contabilizar", "de.emitir", "parametro.editar",
        "ejercicio.cerrar", "cliente.tomar", "estudio.presentar",
    },
    "TESORERO": {
        "lectura", "cartera.aplicar", "banco.conciliar", "banco.regla",
        "nomina.pagar", "de.transmitir", "de.cancelar", "cliente.tomar", "estudio.presentar",
    },
    "RRHH": {"lectura", "empleado.gestionar", "nomina.calcular", "nomina.contabilizar",
             "cliente.tomar"},
    "AUDITOR": {"lectura"},
}


class ErrorSeguridad(Exception):
    pass


class ErrorPermiso(ErrorSeguridad):
    pass


class ErrorMFARequerido(ErrorSeguridad):
    """La contraseña es correcta pero falta el código de la app de autenticación."""
    pass


# --------------------------------------------------------------- contraseñas
def hash_clave(clave: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", clave.encode(), salt, PBKDF2_ITER)
    return f"pbkdf2_sha256${PBKDF2_ITER}${salt.hex()}${dk.hex()}"


def verificar_clave(clave: str, almacenado: str) -> bool:
    try:
        algo, iters, salt_hex, hash_hex = almacenado.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", clave.encode(), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, AttributeError):
        return False


# hash "de relleno" fijo, contra el que se verifica cuando el usuario no
# existe o está inactivo — sin esto, verificar_clave() (PBKDF2, 200.000
# iteraciones) solo se ejecutaba para un usuario real y activo, y la
# diferencia de tiempo de respuesta permitía enumerar qué usuarios existen
_HASH_RELLENO = hash_clave(secrets.token_urlsafe(32))


# --------------------------------------------------------------- permisos
def permisos_de_rol(rol: str) -> set[str]:
    return ROLES.get(rol.upper(), set())


def tiene_permiso(rol: str, requerido: str) -> bool:
    p = permisos_de_rol(rol)
    if "*" in p or requerido in p:
        return True
    if "." in requerido and f"{requerido.split('.')[0]}.*" in p:
        return True
    return False


def exigir(rol: str, requerido: str) -> None:
    if not tiene_permiso(rol, requerido):
        raise ErrorPermiso(f"El rol {rol} no tiene el permiso '{requerido}'")


# --------------------------------------------------------------- usuarios
def crear_usuario(con: sqlite3.Connection, usuario: str, nombre: str, clave: str,
                  rol: str = "AUDITOR", email: str | None = None,
                  actor: str = "sistema") -> int:
    rol = rol.upper()
    if rol not in ROLES:
        raise ErrorSeguridad(f"Rol desconocido: {rol}")
    usuario = (usuario or "").strip()
    if con.execute("SELECT 1 FROM usuario WHERE lower(usuario) = lower(?)", (usuario,)).fetchone():
        raise ErrorSeguridad(f"Ya existe un usuario '{usuario}' (no distingue mayúsculas)")
    try:
        cur = con.execute(
            "INSERT INTO usuario (usuario, nombre, email, rol, clave_hash) VALUES (?, ?, ?, ?, ?)",
            (usuario, nombre, email, rol, hash_clave(clave)),
        )
    except sqlite3.IntegrityError as e:
        raise ErrorSeguridad(f"Usuario duplicado o inválido: {e}") from e
    auditar(con, "crear", "usuario", cur.lastrowid, f"{usuario} rol={rol}", actor)
    con.commit()
    return cur.lastrowid


def contar_usuarios(con: sqlite3.Connection) -> int:
    return con.execute("SELECT COUNT(*) FROM usuario").fetchone()[0]


def necesita_setup(con: sqlite3.Connection) -> bool:
    """True si la seguridad está activa pero todavía no existe ningún usuario:
    hay que crear el primer administrador."""
    from . import config
    return config.seguridad_activa(con) and contar_usuarios(con) == 0


def crear_primer_admin(con: sqlite3.Connection, usuario: str, nombre: str, clave: str) -> int:
    """Crea el usuario administrador inicial. Solo funciona si NO existe ningún usuario."""
    if contar_usuarios(con) > 0:
        raise ErrorSeguridad("Ya existe al menos un usuario; el setup inicial no está disponible")
    if len(clave or "") < 8:
        raise ErrorSeguridad("La contraseña debe tener al menos 8 caracteres")
    return crear_usuario(con, usuario.strip(), nombre.strip(), clave, rol="ADMIN", actor="setup")


def cambiar_rol(con: sqlite3.Connection, usuario_id: int, rol: str, actor: str = "sistema") -> None:
    rol = rol.upper()
    if rol not in ROLES:
        raise ErrorSeguridad(f"Rol desconocido: {rol}")
    con.execute("UPDATE usuario SET rol = ? WHERE id = ?", (rol, usuario_id))
    auditar(con, "cambiar_rol", "usuario", usuario_id, rol, actor)
    con.commit()


def cambiar_clave(con: sqlite3.Connection, usuario_id: int, clave_nueva: str,
                  actor: str = "sistema") -> None:
    con.execute("UPDATE usuario SET clave_hash = ? WHERE id = ?",
                (hash_clave(clave_nueva), usuario_id))
    # sin esto, un token ya emitido seguía siendo válido hasta su expiración
    # (hasta 8 horas) aunque se resetee la contraseña como medida de
    # contención de una cuenta comprometida — igual que ya hace activar(False)
    con.execute("UPDATE sesion SET revocada = 1 WHERE usuario_id = ?", (usuario_id,))
    auditar(con, "cambiar_clave", "usuario", usuario_id, None, actor)
    con.commit()


def activar(con: sqlite3.Connection, usuario_id: int, activo: bool, actor: str = "sistema") -> None:
    con.execute("UPDATE usuario SET activo = ? WHERE id = ?", (int(activo), usuario_id))
    if not activo:
        con.execute("UPDATE sesion SET revocada = 1 WHERE usuario_id = ?", (usuario_id,))
    auditar(con, "activar" if activo else "desactivar", "usuario", usuario_id, None, actor)
    con.commit()


def listar_usuarios(con: sqlite3.Connection) -> list[dict]:
    return [{"id": r["id"], "usuario": r["usuario"], "nombre": r["nombre"],
             "email": r["email"], "rol": r["rol"], "activo": bool(r["activo"]),
             "ultimo_acceso": r["ultimo_acceso"], "totp_activo": bool(r["totp_activo"])}
            for r in con.execute("SELECT * FROM usuario ORDER BY usuario")]


# --------------------------------------------------------------- sesiones
def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _intentos_recientes(con, usuario: str, ip: str | None = None) -> int:
    """Intentos fallidos del usuario dentro de la ventana, contando sólo los
    posteriores al último login exitoso (un acceso correcto limpia el bloqueo).

    Con `ip`, cuenta solo los fallos desde esa IP: si no, cualquiera que supiera
    el nombre de usuario lo dejaba afuera mandando contraseñas malas cada 15
    minutos. El límite por IP de la API (LimiteIP) frena el barrido desde una
    misma IP contra muchos usuarios."""
    usuario = (usuario or "").strip()
    desde = (_ahora() - timedelta(minutes=LOGIN_VENTANA_MIN)).isoformat(timespec="seconds")
    ok = con.execute(
        "SELECT MAX(ts) FROM auditoria WHERE accion = 'login' "
        "AND lower(detalle) = lower(?)", (usuario,),
    ).fetchone()[0]
    if ok and ok > desde:
        desde = ok
    sql = ("SELECT COUNT(*) FROM auditoria WHERE accion = 'login_fallido' "
           "AND lower(detalle) = lower(?) AND ts >= ?")
    params: list = [usuario, desde]
    if ip:
        sql += " AND entidad_id = ?"
        params.append(ip)
    return con.execute(sql, params).fetchone()[0]


_LOGIN_LOCK = threading.Lock()


def login(con: sqlite3.Connection, usuario: str, clave: str,
         codigo_totp: str | None = None, ip: str | None = None) -> dict:
    # el nombre de usuario no distingue mayúsculas ni espacios al costado
    usuario = (usuario or "").strip()
    # el chequeo de "¿ya se pasó del límite?" y el registro del intento
    # fallido no son atómicos entre sí — sin este lock, ráfagas de requests
    # concurrentes podían leer el mismo contador antes de que cualquiera
    # confirmara su fila de auditoría, superando el límite de intentos.
    # Alcanza con un lock en memoria del proceso porque el servicio corre en
    # una sola instancia sin --workers (mismo supuesto que ratelimit.py).
    with _LOGIN_LOCK:
        if (_intentos_recientes(con, usuario, ip) >= LOGIN_MAX_INTENTOS
                or _intentos_recientes(con, usuario) >= LOGIN_MAX_INTENTOS_TOTAL):
            raise ErrorSeguridad(
                f"Demasiados intentos fallidos. Esperá {LOGIN_VENTANA_MIN} minutos "
                "y volvé a probar.")
        u = con.execute("SELECT * FROM usuario WHERE lower(usuario) = lower(?)",
                        (usuario,)).fetchone()
        if u is not None and u["activo"]:
            clave_ok = verificar_clave(clave, u["clave_hash"])
        else:
            verificar_clave(clave, _HASH_RELLENO)   # mismo costo, resultado descartado
            clave_ok = False
        # el código TOTP (si el usuario tiene MFA activo) se valida junto con la
        # contraseña: un fallo de cualquiera de los dos cuenta igual para el bloqueo,
        # así no se puede usar el código como forma de probar contraseñas más rápido.
        mfa_ok = True
        if clave_ok and u["totp_activo"]:
            if not codigo_totp:
                raise ErrorMFARequerido("Ingresá el código de tu app de autenticación.")
            paso = _totp_paso(u["totp_secret"], codigo_totp)
            # un código ya usado no vuelve a servir dentro de su ventana (~90 s)
            mfa_ok = paso is not None and paso > (u["totp_ultimo_paso"] or 0)
        if not clave_ok or not mfa_ok:
            auditar(con, "login_fallido", "usuario", ip, usuario, usuario)
            con.commit()
            restantes = LOGIN_MAX_INTENTOS - _intentos_recientes(con, usuario, ip)
            if not clave_ok:
                msg = "Usuario o contraseña incorrectos."
            else:
                msg = "Código incorrecto."
            if 0 < restantes <= 3:
                plural = "intento" if restantes == 1 else "intentos"
                raise ErrorSeguridad(
                    f"{msg} Te queda{'' if restantes == 1 else 'n'} "
                    f"{restantes} {plural} antes del bloqueo temporal.")
            raise ErrorSeguridad(msg)
    token = secrets.token_urlsafe(32)
    expira = (_ahora() + timedelta(hours=SESION_HORAS)).isoformat(timespec="seconds")
    con.execute("INSERT INTO sesion (token, usuario_id, expira_en) VALUES (?, ?, ?)",
                (token, u["id"], expira))
    con.execute("UPDATE usuario SET ultimo_acceso = ? WHERE id = ?",
                (_ahora().isoformat(timespec="seconds"), u["id"]))
    if u["totp_activo"]:
        con.execute("UPDATE usuario SET totp_ultimo_paso = ? WHERE id = ?", (paso, u["id"]))
    auditar(con, "login", "usuario", u["id"], u["usuario"], u["usuario"])
    con.commit()
    return {"token": token, "expira_en": expira, "usuario": u["usuario"],
            "nombre": u["nombre"], "rol": u["rol"]}


# --------------------------------------------------------------- MFA (TOTP)
def _totp_paso(secreto: str | None, codigo: str) -> int | None:
    """Paso de 30 s al que corresponde `codigo` (tolera uno de desfasaje para
    cada lado), o None si no es válido. Sirve para no aceptar dos veces el
    mismo código."""
    if not secreto or not codigo:
        return None
    import pyotp
    totp = pyotp.TOTP(secreto)
    actual = totp.timecode(_ahora())
    try:
        codigo = codigo.strip()
        for paso in (actual - 1, actual, actual + 1):
            if hmac.compare_digest(totp.generate_otp(paso), codigo):
                return paso
    except Exception:  # noqa: BLE001 - código con formato raro = inválido
        return None
    return None


def _totp_verificar(secreto: str | None, codigo: str) -> bool:
    if not secreto or not codigo:
        return False
    import pyotp
    try:
        return pyotp.TOTP(secreto).verify(codigo.strip(), valid_window=1)
    except Exception:
        return False


def mfa_generar_secreto(con: sqlite3.Connection, usuario_id: int) -> dict:
    """Genera un secreto TOTP nuevo y lo guarda SIN activar (queda pendiente de
    `mfa_confirmar`, que recién ahí lo activa). Devuelve el secreto, la URI
    otpauth:// y un QR en SVG para escanear con la app de autenticación."""
    import pyotp
    u = con.execute("SELECT usuario, totp_activo FROM usuario WHERE id = ?", (usuario_id,)).fetchone()
    if u is None:
        raise ErrorSeguridad(f"Usuario {usuario_id} no existe")
    if u["totp_activo"]:
        # generar un secreto nuevo apagaba el MFA activo sin pedir código
        raise ErrorSeguridad("La verificación en dos pasos ya está activa. "
                             "Para cambiar de app, desactivala primero con un código.")
    secreto = pyotp.random_base32()
    con.execute("UPDATE usuario SET totp_secret = ?, totp_activo = 0 WHERE id = ?",
                (secreto, usuario_id))
    con.commit()
    uri = pyotp.totp.TOTP(secreto).provisioning_uri(name=u["usuario"], issuer_name="Aranduka")
    return {"secreto": secreto, "otpauth_uri": uri, "qr_svg": _qr_svg(uri)}


def _qr_svg(datos_url: str, escala: int = 4) -> str:
    try:
        import segno
    except ImportError:  # pragma: no cover
        return ""
    import io
    buf = io.BytesIO()
    segno.make(datos_url, error="m").save(buf, kind="svg", scale=escala, border=2, xmldecl=False)
    return buf.getvalue().decode("utf-8")


def mfa_confirmar(con: sqlite3.Connection, usuario_id: int, codigo: str,
                  actor: str = "sistema") -> None:
    """Confirma el secreto generado por `mfa_generar_secreto` con un código
    válido de la app: recién ahí el MFA queda activo de verdad."""
    u = con.execute("SELECT usuario, totp_secret FROM usuario WHERE id = ?",
                    (usuario_id,)).fetchone()
    if u is None:
        raise ErrorSeguridad(f"Usuario {usuario_id} no existe")
    if not u["totp_secret"]:
        raise ErrorSeguridad("Primero generá el código QR con /auth/mfa/iniciar")
    if not _totp_verificar(u["totp_secret"], codigo):
        raise ErrorSeguridad("Código incorrecto")
    con.execute("UPDATE usuario SET totp_activo = 1 WHERE id = ?", (usuario_id,))
    auditar(con, "mfa_activar", "usuario", usuario_id, u["usuario"], actor)
    con.commit()


def mfa_desactivar(con: sqlite3.Connection, usuario_id: int, actor: str = "sistema", *,
                   codigo: str | None = None, exigir_codigo: bool = False) -> None:
    """Desactiva el segundo factor. En autoservicio (`exigir_codigo=True`) pide un
    código válido de la app: si no, quien robe una sesión abierta lo apaga y la
    cuenta queda solo con contraseña. Un ADMIN recuperando una cuenta con el
    dispositivo perdido lo hace sin código."""
    u = con.execute("SELECT usuario, totp_secret, totp_activo FROM usuario WHERE id = ?",
                    (usuario_id,)).fetchone()
    if u is None:
        raise ErrorSeguridad(f"Usuario {usuario_id} no existe")
    if exigir_codigo and u["totp_activo"] and not _totp_verificar(u["totp_secret"], codigo or ""):
        raise ErrorSeguridad("Código incorrecto: ingresá el código de 6 dígitos de tu app")
    con.execute("UPDATE usuario SET totp_secret = NULL, totp_activo = 0 WHERE id = ?",
                (usuario_id,))
    auditar(con, "mfa_desactivar", "usuario", usuario_id, u["usuario"], actor)
    con.commit()


def usuario_de_token(con: sqlite3.Connection, token: str) -> dict:
    s = con.execute(
        "SELECT s.*, u.usuario, u.nombre, u.rol, u.activo, u.totp_activo FROM sesion s "
        "JOIN usuario u ON u.id = s.usuario_id WHERE s.token = ?", (token,),
    ).fetchone()
    if s is None or s["revocada"] or not s["activo"]:
        raise ErrorSeguridad("Sesión inválida")
    if s["expira_en"] < _ahora().isoformat(timespec="seconds"):
        raise ErrorSeguridad("Sesión expirada")
    return {"usuario_id": s["usuario_id"], "usuario": s["usuario"],
            "nombre": s["nombre"], "rol": s["rol"],
            "totp_activo": bool(s["totp_activo"])}


def logout(con: sqlite3.Connection, token: str) -> None:
    con.execute("UPDATE sesion SET revocada = 1 WHERE token = ?", (token,))
    con.commit()


def con_usuario(nombre: str):
    """Context manager ligero para fijar el usuario efectivo de la auditoría."""
    class _Ctx:
        def __enter__(self):
            self._tok = USUARIO_ACTUAL.set(nombre)
            return self

        def __exit__(self, *exc):
            USUARIO_ACTUAL.reset(self._tok)
            return False
    return _Ctx()


# --------------------------------------------------------------- auditoría
def verificar_auditoria(con: sqlite3.Connection) -> dict:
    """Recalcula la cadena de hash y detecta la primera fila alterada."""
    filas = con.execute(
        "SELECT id, ts, usuario, accion, entidad, entidad_id, detalle, hash_anterior, hash "
        "FROM auditoria WHERE hash IS NOT NULL ORDER BY id"
    ).fetchall()
    prev = ""
    for f in filas:
        payload = "|".join([f["ts"], f["usuario"], f["accion"], f["entidad"],
                            f["entidad_id"] or "", f["detalle"] or "", prev])
        esperado = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        if f["hash_anterior"] != prev or f["hash"] != esperado:
            return {"integra": False, "fila_alterada": f["id"],
                    "total_verificadas": len(filas)}
        prev = f["hash"]
    return {"integra": True, "fila_alterada": None, "total_verificadas": len(filas)}


def consultar_auditoria(con: sqlite3.Connection, *, entidad: str | None = None,
                        usuario: str | None = None, accion: str | None = None,
                        limite: int = 200) -> list[dict]:
    sql = "SELECT id, ts, usuario, accion, entidad, entidad_id, detalle FROM auditoria WHERE 1=1"
    params: list = []
    for campo, valor in (("entidad", entidad), ("usuario", usuario), ("accion", accion)):
        if valor:
            sql += f" AND {campo} = ?"
            params.append(valor)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limite)
    return [dict(r) for r in con.execute(sql, params)]
