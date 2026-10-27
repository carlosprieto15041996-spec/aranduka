import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, seguridad, backups
from contabilidad.asientos import Linea
from contabilidad.db import USUARIO_ACTUAL
from contabilidad.plan_base import PLAN_BASE


# ---------------- contraseñas ----------------
def test_hash_y_verificacion_clave():
    h = seguridad.hash_clave("secreta123")
    assert seguridad.verificar_clave("secreta123", h)
    assert not seguridad.verificar_clave("otra", h)
    assert seguridad.hash_clave("x") != seguridad.hash_clave("x")   # salt distinto


# ---------------- permisos / segregación de funciones ----------------
def test_segregacion_funciones():
    # el CONTADOR registra pero NO aplica cobros ni paga nóminas
    assert seguridad.tiene_permiso("CONTADOR", "asiento.crear")
    assert not seguridad.tiene_permiso("CONTADOR", "cartera.aplicar")
    assert not seguridad.tiene_permiso("CONTADOR", "nomina.pagar")
    # el TESORERO paga pero NO registra asientos
    assert seguridad.tiene_permiso("TESORERO", "cartera.aplicar")
    assert seguridad.tiene_permiso("TESORERO", "nomina.pagar")
    assert not seguridad.tiene_permiso("TESORERO", "asiento.crear")
    # AUDITOR solo lectura
    assert seguridad.tiene_permiso("AUDITOR", "lectura")
    assert not seguridad.tiene_permiso("AUDITOR", "asiento.crear")
    # ADMIN todo
    assert seguridad.tiene_permiso("ADMIN", "cualquier.cosa")
    # comodín de familia
    assert seguridad.tiene_permiso("TESORERO", "banco.conciliar")


def test_exigir_lanza():
    seguridad.exigir("CONTADOR", "asiento.crear")
    with pytest.raises(seguridad.ErrorPermiso):
        seguridad.exigir("CONTADOR", "nomina.pagar")


# ---------------- usuarios y sesiones ----------------
def test_login_se_bloquea_tras_muchos_intentos(con):
    seguridad.crear_usuario(con, "victima", "V", "clave-correcta-1", rol="AUDITOR")
    for _ in range(seguridad.LOGIN_MAX_INTENTOS):
        with pytest.raises(seguridad.ErrorSeguridad):
            seguridad.login(con, "victima", "mala")
    # ahora hasta la clave correcta rebota: está bloqueado
    with pytest.raises(seguridad.ErrorSeguridad, match="Demasiados intentos"):
        seguridad.login(con, "victima", "clave-correcta-1")
    # otro usuario no queda afectado
    seguridad.crear_usuario(con, "otro", "O", "clave-correcta-2", rol="AUDITOR")
    assert seguridad.login(con, "otro", "clave-correcta-2")["token"]


def test_bloqueo_de_un_atacante_no_deja_afuera_al_usuario_desde_otra_ip(con):
    # antes el bloqueo contaba por usuario sin importar la IP: cualquiera que
    # supiera el nombre (p. ej. 'admin') lo dejaba afuera para siempre.
    seguridad.crear_usuario(con, "jefa", "J", "clave-correcta-3", rol="AUDITOR")
    for _ in range(seguridad.LOGIN_MAX_INTENTOS):
        with pytest.raises(seguridad.ErrorSeguridad):
            seguridad.login(con, "jefa", "mala", ip="6.6.6.6")
    with pytest.raises(seguridad.ErrorSeguridad, match="Demasiados intentos"):
        seguridad.login(con, "jefa", "clave-correcta-3", ip="6.6.6.6")
    # la dueña de la cuenta, desde su IP, entra igual
    assert seguridad.login(con, "jefa", "clave-correcta-3", ip="1.1.1.1")["token"]


def test_ataque_repartido_en_muchas_ips_igual_se_frena(con):
    seguridad.crear_usuario(con, "jefe", "J", "clave-correcta-4", rol="AUDITOR")
    for i in range(seguridad.LOGIN_MAX_INTENTOS_TOTAL):
        with pytest.raises(seguridad.ErrorSeguridad):
            seguridad.login(con, "jefe", "mala", ip=f"10.0.{i // 250}.{i % 250}")
    with pytest.raises(seguridad.ErrorSeguridad, match="Demasiados intentos"):
        seguridad.login(con, "jefe", "clave-correcta-4", ip="1.1.1.1")


def test_codigo_mfa_no_se_puede_reusar(con):
    uid = seguridad.crear_usuario(con, "mfa2", "M", "clave-fuerte-2", rol="AUDITOR")
    r = seguridad.mfa_generar_secreto(con, uid)
    seguridad.mfa_confirmar(con, uid, _codigo_valido(r["secreto"]))
    codigo = _codigo_valido(r["secreto"])
    assert seguridad.login(con, "mfa2", "clave-fuerte-2", codigo_totp=codigo)["token"]
    # el mismo código, robado o mirado por encima del hombro, ya no sirve
    with pytest.raises(seguridad.ErrorSeguridad, match="Código incorrecto"):
        seguridad.login(con, "mfa2", "clave-fuerte-2", codigo_totp=codigo)


def test_login_exitoso_limpia_el_contador(con):
    seguridad.crear_usuario(con, "distraida", "D", "clave-buena-9", rol="AUDITOR")
    for _ in range(seguridad.LOGIN_MAX_INTENTOS - 1):
        with pytest.raises(seguridad.ErrorSeguridad):
            seguridad.login(con, "distraida", "mala")
    # al 7º fallo todavía entra con la correcta
    assert seguridad.login(con, "distraida", "clave-buena-9")["token"]
    # y el contador se reinició: puede volver a fallar sin bloquearse de inmediato
    with pytest.raises(seguridad.ErrorSeguridad, match="incorrect"):
        seguridad.login(con, "distraida", "mala")


def test_login_y_token(con):
    seguridad.crear_usuario(con, "jperez", "Juan Pérez", "clave-fuerte", rol="CONTADOR")
    with pytest.raises(seguridad.ErrorSeguridad):
        seguridad.login(con, "jperez", "mala")
    r = seguridad.login(con, "jperez", "clave-fuerte")
    assert r["rol"] == "CONTADOR" and r["token"]
    u = seguridad.usuario_de_token(con, r["token"])
    assert u["usuario"] == "jperez"
    seguridad.logout(con, r["token"])
    with pytest.raises(seguridad.ErrorSeguridad):
        seguridad.usuario_de_token(con, r["token"])
    # el nombre de usuario no distingue mayúsculas ni espacios
    assert seguridad.login(con, "  JPerez ", "clave-fuerte")["rol"] == "CONTADOR"
    with pytest.raises(seguridad.ErrorSeguridad):
        seguridad.crear_usuario(con, "JPEREZ", "Otro", "x", rol="AUDITOR")


def test_desactivar_revoca_sesiones(con):
    uid = seguridad.crear_usuario(con, "ana", "Ana", "clave-fuerte", rol="TESORERO")
    tok = seguridad.login(con, "ana", "clave-fuerte")["token"]
    seguridad.activar(con, uid, False)
    with pytest.raises(seguridad.ErrorSeguridad):
        seguridad.usuario_de_token(con, tok)


def test_admin_cambia_clave_de_otro(con):
    uid = seguridad.crear_usuario(con, "beto", "Beto", "clave-vieja-1", rol="AUDITOR")
    seguridad.cambiar_clave(con, uid, "clave-nueva-2", actor="admin")
    with pytest.raises(seguridad.ErrorSeguridad):
        seguridad.login(con, "beto", "clave-vieja-1")
    assert seguridad.login(con, "beto", "clave-nueva-2")["token"]


def test_cambiar_clave_revoca_sesiones_activas(con):
    # antes, resetear la contraseña de una cuenta comprometida como medida de
    # contención no era efectivo de inmediato: el token ya emitido seguía
    # sirviendo hasta las 8 horas de expiración
    uid = seguridad.crear_usuario(con, "beto", "Beto", "clave-vieja-1", rol="AUDITOR")
    tok = seguridad.login(con, "beto", "clave-vieja-1")["token"]
    seguridad.usuario_de_token(con, tok)   # todavía válido
    seguridad.cambiar_clave(con, uid, "clave-nueva-2", actor="admin")
    with pytest.raises(seguridad.ErrorSeguridad):
        seguridad.usuario_de_token(con, tok)


# ---------------- MFA (TOTP) ----------------
def _codigo_valido(secreto):
    import pyotp
    return pyotp.TOTP(secreto).now()


def test_mfa_flujo_completo(con):
    uid = seguridad.crear_usuario(con, "mfa1", "M", "clave-fuerte-1", rol="AUDITOR")
    # antes de confirmar, el login no pide código
    assert seguridad.login(con, "mfa1", "clave-fuerte-1")["token"]
    r = seguridad.mfa_generar_secreto(con, uid)
    assert r["secreto"] and r["otpauth_uri"].startswith("otpauth://") and "<svg" in r["qr_svg"]
    # todavía no está activo: el login sigue sin pedir código
    assert seguridad.login(con, "mfa1", "clave-fuerte-1")["token"]
    with pytest.raises(seguridad.ErrorSeguridad, match="incorrecto"):
        seguridad.mfa_confirmar(con, uid, "000000")
    seguridad.mfa_confirmar(con, uid, _codigo_valido(r["secreto"]))
    # ahora sí: sin código, rebota pidiéndolo
    with pytest.raises(seguridad.ErrorMFARequerido):
        seguridad.login(con, "mfa1", "clave-fuerte-1")
    with pytest.raises(seguridad.ErrorSeguridad, match="Código incorrecto"):
        seguridad.login(con, "mfa1", "clave-fuerte-1", codigo_totp="000000")
    assert seguridad.login(con, "mfa1", "clave-fuerte-1",
                           codigo_totp=_codigo_valido(r["secreto"]))["token"]
    seguridad.mfa_desactivar(con, uid)
    assert seguridad.login(con, "mfa1", "clave-fuerte-1")["token"]


def test_totp_activo_en_usuario_de_token_y_listar_usuarios(con):
    uid = seguridad.crear_usuario(con, "mfa3", "M3", "clave-fuerte-3", rol="AUDITOR")
    tok = seguridad.login(con, "mfa3", "clave-fuerte-3")["token"]
    # sin MFA: totp_activo en falso en ambos lugares
    assert seguridad.usuario_de_token(con, tok)["totp_activo"] is False
    fila = next(u for u in seguridad.listar_usuarios(con) if u["usuario"] == "mfa3")
    assert fila["totp_activo"] is False
    # activa el MFA
    r = seguridad.mfa_generar_secreto(con, uid)
    seguridad.mfa_confirmar(con, uid, _codigo_valido(r["secreto"]))
    assert seguridad.usuario_de_token(con, tok)["totp_activo"] is True
    fila = next(u for u in seguridad.listar_usuarios(con) if u["usuario"] == "mfa3")
    assert fila["totp_activo"] is True
    # y vuelve a falso al desactivarlo
    seguridad.mfa_desactivar(con, uid)
    assert seguridad.usuario_de_token(con, tok)["totp_activo"] is False
    fila = next(u for u in seguridad.listar_usuarios(con) if u["usuario"] == "mfa3")
    assert fila["totp_activo"] is False


def test_mfa_codigo_incorrecto_cuenta_para_el_bloqueo(con):
    uid = seguridad.crear_usuario(con, "mfa2", "M2", "clave-fuerte-2", rol="AUDITOR")
    r = seguridad.mfa_generar_secreto(con, uid)
    seguridad.mfa_confirmar(con, uid, _codigo_valido(r["secreto"]))
    for _ in range(seguridad.LOGIN_MAX_INTENTOS):
        with pytest.raises(seguridad.ErrorSeguridad):
            seguridad.login(con, "mfa2", "clave-fuerte-2", codigo_totp="000000")
    with pytest.raises(seguridad.ErrorSeguridad, match="Demasiados intentos"):
        seguridad.login(con, "mfa2", "clave-fuerte-2", codigo_totp=_codigo_valido(r["secreto"]))


# ---------------- auditoría encadenada ----------------
def test_auditoria_cadena_integra(con):
    asientos.registrar(con, "2026-01-02", "a", [Linea("5720", debe=100), Linea("1000", haber=100)])
    asientos.registrar(con, "2026-01-03", "b", [Linea("5720", debe=50), Linea("1000", haber=50)])
    r = seguridad.verificar_auditoria(con)
    assert r["integra"] and r["total_verificadas"] >= 2


def test_auditoria_detecta_manipulacion(con):
    asientos.registrar(con, "2026-01-02", "a", [Linea("5720", debe=100), Linea("1000", haber=100)])
    asientos.registrar(con, "2026-01-03", "b", [Linea("5720", debe=50), Linea("1000", haber=50)])
    fila = con.execute("SELECT id FROM auditoria ORDER BY id LIMIT 1").fetchone()["id"]
    con.execute("UPDATE auditoria SET detalle = 'ALTERADO' WHERE id = ?", (fila,))
    con.commit()
    r = seguridad.verificar_auditoria(con)
    assert not r["integra"] and r["fila_alterada"] == fila


def test_usuario_contextvar_en_auditoria(con):
    with seguridad.con_usuario("jperez"):
        asientos.registrar(con, "2026-01-02", "a", [Linea("5720", debe=100), Linea("1000", haber=100)])
    fila = con.execute("SELECT usuario FROM auditoria WHERE accion='registrar' ORDER BY id DESC LIMIT 1").fetchone()
    assert fila["usuario"] == "jperez"


# ---------------- backups ----------------
import shutil as _sh

_EN_PG = bool(os.environ.get("ARANDUKA_TEST_PG") == "1" and os.environ.get("DATABASE_URL"))
# En PostgreSQL las copias usan pg_dump/psql: si el cliente no está, se omiten esas pruebas.
_SIN_PGDUMP = _EN_PG and not _sh.which("pg_dump")
_skip_pg_bkp = pytest.mark.skipif(_SIN_PGDUMP, reason="requiere el cliente de PostgreSQL (pg_dump)")


@pytest.mark.skipif(_EN_PG, reason="restauración por archivo: semántica específica de SQLite "
                                   "(en PostgreSQL se usa pg_dump/psql)")
def test_backup_restaurar_sqlite(con, tmp_path):
    asientos.registrar(con, "2026-01-02", "a", [Linea("5720", debe=100), Linea("1000", haber=100)])
    r = backups.crear_backup(comprimir=False)
    asientos.registrar(con, "2026-01-03", "b", [Linea("5720", debe=1), Linea("1000", haber=1)])
    con.close()
    res = backups.restaurar(r["archivo"], confirmar=True)
    assert res["respaldo_previo"]
    c2 = conectar()
    n = c2.execute("SELECT COUNT(*) FROM asiento").fetchone()[0]
    c2.close()
    assert n == 1


@_skip_pg_bkp
def test_backup_crear_listar_verificar(con, tmp_path):
    asientos.registrar(con, "2026-01-02", "a", [Linea("5720", debe=100), Linea("1000", haber=100)])
    r = backups.crear_backup(comprimir=True)
    assert r["comprimido"] and Path(r["archivo"]).exists()
    assert backups.verificar(r["archivo"])
    assert any(b["archivo"] == Path(r["archivo"]).name for b in backups.listar_backups())


@_skip_pg_bkp
def test_etiqueta_de_backup_no_sale_de_la_carpeta(con, tmp_path):
    r = backups.crear_backup(comprimir=False, etiqueta="../../afuera")
    assert Path(r["archivo"]).parent == backups.dir_backups()
    assert Path(r["archivo"]).name.endswith("-afuera.db")


@pytest.mark.skipif(_EN_PG, reason="caso SQLite (en PostgreSQL usa pg_dump por empresa)")
def test_backup_incluye_la_contabilidad_de_cada_empresa(control):
    """Regresión: la copia guardaba solo la base de control (usuarios y lista
    de empresas): la contabilidad de los clientes no se respaldaba."""
    from contabilidad import empresas, terceros
    from contabilidad.db import conectar_empresa
    slug = empresas.crear(control, "Cliente Respaldado")["slug"]
    c = conectar_empresa(slug)
    terceros.crear(c, "CLIENTE", "Dato importante")
    c.close()
    r = backups.crear_backup()
    assert r["empresas"] == 1
    assert all(b["archivo"].startswith("aranduka-") and "." in b["archivo"]
               for b in backups.listar_backups())
    c = conectar_empresa(slug)
    c.execute("DELETE FROM tercero")
    c.commit()
    c.close()
    control.close()
    res = backups.restaurar(Path(r["archivo"]).name, confirmar=True)
    assert res["empresas"] == 1
    c = conectar_empresa(slug)
    assert c.execute("SELECT COUNT(*) FROM tercero WHERE nombre = 'Dato importante'").fetchone()[0] == 1
    c.close()


def test_restaurar_exige_confirmacion(con):
    with pytest.raises(backups.ErrorBackup):   # sin confirmar=True aborta antes de tocar el archivo
        backups.restaurar("cualquier-copia.db")
