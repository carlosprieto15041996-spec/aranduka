"""Directorio multiempresa: crear clientes, cada uno con su base aislada.

Usa el fixture `control` compartido de conftest.py: en el leg de PostgreSQL
crea y borra las bases `<base>_e_<slug>` reales por cada test.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import empresas, config, asientos, reportes
from contabilidad.asientos import Linea
from contabilidad.db import conectar, conectar_empresa, inicializar, slugificar


def test_slugificar():
    assert slugificar("Comercial Aurora S.A.") == "comercial_aurora_s_a"
    assert slugificar("Panadería Ñandutí") == "panaderia_nanduti"
    assert slugificar("  ") == "empresa"


def test_crear_empresa_con_base_propia(control):
    e = empresas.crear(control, "Comercial Aurora SA", "80012345-0")
    assert e["slug"] == "comercial_aurora_sa"
    assert e["dv"] == 0 and e["tipo_persona"] == "juridica"
    assert [x["nombre"] for x in empresas.listar(control)] == ["Comercial Aurora SA"]

    c = conectar_empresa(e["slug"])
    try:
        assert config.get(c, "fe_razon_social") == "Comercial Aurora SA"
        assert config.get(c, "fe_ruc") == "80012345"
        assert c.execute("SELECT COUNT(*) FROM cuenta").fetchone()[0] > 0   # plan base cargado
        assert c.execute("SELECT COUNT(*) FROM ejercicio").fetchone()[0] == 1
    finally:
        c.close()


def test_empresas_aisladas(control):
    a = empresas.crear(control, "Empresa A")
    b = empresas.crear(control, "Empresa B")
    ca = conectar_empresa(a["slug"])
    asientos.registrar(ca, "2026-01-02", "solo de A",
                       [Linea("5720", debe=100), Linea("1000", haber=100)])
    ca.close()
    cb = conectar_empresa(b["slug"])
    try:
        assert cb.execute("SELECT COUNT(*) FROM asiento").fetchone()[0] == 0   # B no ve nada de A
        assert reportes.balance_comprobacion(cb)["cuadra"]
    finally:
        cb.close()


def test_slug_no_colisiona(control):
    # dos clientes con el mismo nombre pero distinto RUC: slug distinto
    a = empresas.crear(control, "Panadería", "80069090-7")
    b = empresas.crear(control, "Panadería", "80012345-0")
    assert a["slug"] != b["slug"] and b["slug"].startswith("panaderia")


def test_no_duplica_cliente(control):
    empresas.crear(control, "Comercial Sur SA", "80069090-7")
    # mismo RUC -> rechazado
    with pytest.raises(empresas.ErrorEmpresa):
        empresas.crear(control, "Comercial Sur", "80069090-7")
    # mismo nombre sin RUC -> rechazado
    empresas.crear(control, "Kiosco Doña Ana")
    with pytest.raises(empresas.ErrorEmpresa):
        empresas.crear(control, "kiosco doña ana")


def test_login_funciona_con_empresas_cargadas(control, monkeypatch):
    """Regresión: el admin vive en la base de control, no en la de la empresa.
    Con empresas cargadas y seguridad activa, /auth/login debe seguir funcionando."""
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import seguridad
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    control.commit()
    empresas.crear(control, "Cliente Uno")          # ahora hay_empresas = True

    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        r = cli.post("/auth/login", json={"usuario": "admin", "clave": "clave-larga-123"})
        assert r.status_code == 200 and r.json()["token"]
        # y con la cabecera de empresa puesta también
        r2 = cli.post("/auth/login", headers={"X-Empresa": "cliente_uno"},
                      json={"usuario": "admin", "clave": "clave-larga-123"})
        assert r2.status_code == 200


def test_asignacion_de_clientes_por_usuario(control):
    from contabilidad import seguridad
    seguridad.crear_usuario(control, "juan", "Juan", "clave-larga-123", rol="CONTADOR", actor="setup")
    seguridad.crear_usuario(control, "ana", "Ana", "clave-larga-123", rol="CONTADOR", actor="setup")
    control.commit()
    a = empresas.crear(control, "Cliente A")
    b = empresas.crear(control, "Cliente B")
    empresas.asignar(control, a["slug"], "juan", encargado=True)
    empresas.asignar(control, a["slug"], "ana")
    empresas.asignar(control, b["slug"], "ana", encargado=True)

    # juan solo ve A; ana ve A y B; el admin ve todo
    assert [e["slug"] for e in empresas.listar(control, usuario="juan", solo_asignadas=True)] == [a["slug"]]
    assert sorted(e["slug"] for e in empresas.listar(control, usuario="ana", solo_asignadas=True)) == \
        sorted([a["slug"], b["slug"]])
    assert len(empresas.listar(control)) == 2

    la = next(e for e in empresas.listar(control) if e["slug"] == a["slug"])
    assert la["encargado"] == "Juan" and len(la["equipo"]) == 2

    assert empresas.puede_ver(control, a["slug"], "juan", "CONTADOR")
    assert not empresas.puede_ver(control, b["slug"], "juan", "CONTADOR")
    assert empresas.puede_ver(control, b["slug"], "juan", "ADMIN")

    # cambiar el encargado: solo uno a la vez
    empresas.asignar(control, a["slug"], "ana", encargado=True)
    la = next(e for e in empresas.listar(control) if e["slug"] == a["slug"])
    assert la["encargado_usuario"] == "ana"

    empresas.desasignar(control, a["slug"], "juan")
    assert not empresas.puede_ver(control, a["slug"], "juan", "CONTADOR")


def test_operador_toma_cliente_libre(control):
    from contabilidad import seguridad
    seguridad.crear_usuario(control, "juan", "Juan", "clave-larga-123", rol="CONTADOR", actor="setup")
    seguridad.crear_usuario(control, "ana", "Ana", "clave-larga-123", rol="CONTADOR", actor="setup")
    control.commit()
    a = empresas.crear(control, "Cliente A")
    b = empresas.crear(control, "Cliente B")

    # ambos aparecen en el pool libre
    assert sorted(e["slug"] for e in empresas.disponibles(control)) == sorted([a["slug"], b["slug"]])

    empresas.reclamar(control, a["slug"], "juan")
    # A sale del pool; juan queda de encargado
    assert [e["slug"] for e in empresas.disponibles(control)] == [b["slug"]]
    la = next(e for e in empresas.listar(control) if e["slug"] == a["slug"])
    assert la["encargado_usuario"] == "juan"
    assert [e["slug"] for e in empresas.listar(control, usuario="juan", solo_asignadas=True)] == [a["slug"]]

    # ana no puede robarlo
    with pytest.raises(empresas.ErrorEmpresa):
        empresas.reclamar(control, a["slug"], "ana")
    # pero juan re-reclamando es no-op
    empresas.reclamar(control, a["slug"], "juan")


def test_operador_crea_cliente_y_queda_de_encargado(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import seguridad
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    seguridad.crear_usuario(control, "juan", "Juan", "clave-larga-123", rol="CONTADOR", actor="admin")
    control.commit()

    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        tok = cli.post("/auth/login", json={"usuario": "juan", "clave": "clave-larga-123"}).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        r = cli.post("/empresas", headers=h, json={"nombre": "Panadería Juan", "plan_base": False})
        assert r.status_code == 201
        slug = r.json()["slug"]
        # queda asignado a juan y solo él lo ve
        assert [e["slug"] for e in cli.get("/empresas", headers=h).json()] == [slug]
        assert cli.get("/empresas", headers=h).json()[0]["encargado_usuario"] == "juan"
        # reasignar el equipo sigue siendo solo del ADMIN
        assert cli.post(f"/empresas/{slug}/equipo", headers=h, json={"usuario": "admin"}).status_code == 403


def test_middleware_bloquea_cliente_no_asignado(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import seguridad
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    seguridad.crear_usuario(control, "juan", "Juan", "clave-larga-123", rol="CONTADOR", actor="admin")
    control.commit()
    a = empresas.crear(control, "Cliente A")
    b = empresas.crear(control, "Cliente B")
    empresas.asignar(control, a["slug"], "juan")

    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        tok = cli.post("/auth/login", json={"usuario": "juan", "clave": "clave-larga-123"}).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        # juan ve solo su cliente en la lista
        r = cli.get("/empresas", headers=h)
        assert [e["slug"] for e in r.json()] == [a["slug"]]
        # y no puede tocar datos del cliente B
        assert cli.get("/dashboard", headers={**h, "X-Empresa": b["slug"]}).status_code == 403
        assert cli.get("/dashboard", headers={**h, "X-Empresa": a["slug"]}).status_code == 200
        # regresión: /auth/me y /empresas NO deben 403 aunque venga un X-Empresa
        # ajeno en la cabecera (queda uno viejo guardado en el navegador)
        assert cli.get("/auth/me", headers={**h, "X-Empresa": b["slug"]}).status_code == 200
        assert cli.get("/empresas", headers={**h, "X-Empresa": b["slug"]}).status_code == 200
        # el admin sí ve las dos
        atok = cli.post("/auth/login", json={"usuario": "admin", "clave": "clave-larga-123"}).json()["token"]
        r = cli.get("/empresas", headers={"Authorization": f"Bearer {atok}"})
        assert len(r.json()) == 2

        # el calendario del estudio ahora lo ve el contador, pero SÓLO su cartera
        for ep in ("/estudio/avisos", "/estudio/checklist", "/estudio/cola",
                   "/estudio/calendario", "/estudio/tablero", "/estudio/obligaciones"):
            assert cli.get(ep, headers=h).status_code == 200, ep
        # ...y la config del estudio + las vistas de sistema le siguen dando 403
        for ep in ("/estudio/config", "/honorarios/tablero", f"/empresas/{a['slug']}/equipo",
                   "/usuarios", "/roles", "/auditoria"):
            assert cli.get(ep, headers=h).status_code == 403, ep
        # y al admin no (algunas necesitan contexto de empresa, por eso no exijo 200)
        for ep in ("/estudio/avisos", "/estudio/cola", "/honorarios/tablero", "/usuarios", "/roles"):
            assert cli.get(ep, headers={"Authorization": f"Bearer {atok}"}).status_code == 200, ep


def test_ficha_cliente(control):
    e = empresas.crear(control, "Juana Pérez", "4785302-6",
                       ficha={"tipo_persona": "fisica", "regimen_renta": "irp", "mes_cierre": 12})
    assert e["tipo_persona"] == "fisica" and e["regimen_renta"] == "irp"
    empresas.actualizar(control, e["slug"], {"actividad": "Servicios profesionales", "regimen_iva": "general"})
    f = empresas.obtener(control, e["slug"])
    assert f["actividad"] == "Servicios profesionales"


def test_ficha_rechaza_dv_malo(control):
    with pytest.raises(empresas.ErrorEmpresa):
        empresas.crear(control, "X SA", "80012345-9")   # DV correcto es 0
    with pytest.raises(empresas.ErrorEmpresa):
        empresas.crear(control, "Y SA", ficha={"mes_cierre": 13})


def test_ficha_fiscal(control):
    e = empresas.crear(control, "Retenedora SA", "80017578-6", ficha={
        "es_agente_retencion": True, "tiene_empleados": True,
        "inicio_actividades": "2019-03-01", "obligaciones_ruc": "211 - 725 - 955"})
    f = empresas.obtener(control, e["slug"])
    assert f["es_agente_retencion"] == 1 and f["tiene_empleados"] == 1
    assert f["es_agente_percepcion"] == 0                      # default
    assert f["inicio_actividades"] == "2019-03-01"
    # el flag de agente de retención se refleja en la base del cliente
    ce = conectar_empresa(e["slug"])
    assert config.get(ce, "es_agente_retencion") == "1"
    ce.close()

    # un False explícito no se pierde
    empresas.actualizar(control, e["slug"], {"es_agente_retencion": False})
    assert empresas.obtener(control, e["slug"])["es_agente_retencion"] == 0

    with pytest.raises(empresas.ErrorEmpresa):
        empresas.actualizar(control, e["slug"], {"inicio_actividades": "ayer"})


def test_tablero_estudio(control):
    from contabilidad import estudio
    empresas.crear(control, "Aurora SA", "80012345-0")
    empresas.crear(control, "Beta SA", "80069090-7", ficha={"regimen_iva": "ninguno"})
    t = estudio.tablero(control, periodo="2026-07", hoy="2026-08-01")
    assert t["resumen"]["clientes"] == 2
    porslug = {c["slug"]: c for c in t["clientes"]}
    # RUC ...5 -> vence el 17 del mes siguiente
    assert porslug["aurora_sa"]["vence_iva"] == "2026-08-17"
    assert any(a["tipo"] == "sin_movimientos" for a in porslug["aurora_sa"]["alertas"])
    # regimen_iva 'ninguno' -> sin bloque IVA
    assert porslug["beta_sa"].get("iva") is None


def test_vencimiento_set():
    from contabilidad.estudio import vencimiento_set
    assert vencimiento_set("80012345-0", "2026-03") == "2026-04-07"   # termina en 0 -> día 7
    assert vencimiento_set("1234567-9", "2026-12") == "2027-01-25"    # termina en 9, cruza año
    assert vencimiento_set(None, "2026-03") is None


def test_checklist_mensual(control):
    from contabilidad import estudio, asientos
    e = empresas.crear(control, "Aurora SA")
    ca = conectar_empresa(e["slug"])
    asientos.registrar(ca, "2026-08-05", "venta", [asientos.Linea("1000", debe=100), asientos.Linea("7000", haber=100)])
    ca.close()

    d = estudio.checklist(control, "2026-08")
    fila = next(c for c in d["clientes"] if c["slug"] == e["slug"])
    items = {i["clave"]: i for i in fila["items"]}
    assert items["ventas"]["auto"] is True
    assert items["banco"]["hecho"] is False and items["banco"]["auto"] is False

    estudio.checklist_set(control, e["slug"], "2026-08", "banco", True, "conciliado con extracto")
    d2 = estudio.checklist(control, "2026-08")
    fila2 = next(c for c in d2["clientes"] if c["slug"] == e["slug"])
    b = next(i for i in fila2["items"] if i["clave"] == "banco")
    assert b["hecho"] is True and b["nota"] == "conciliado con extracto"


def test_cola_operativa_prioriza_y_conserva_accion_manual(control):
    from contabilidad import estudio, honorarios
    e = empresas.crear(control, "Aurora SA", "80017726-6")
    honorarios.plan_set(control, e["slug"], 1_000_000)

    cola = estudio.cola_operativa(control, periodo="2026-09", hoy="2026-09-25")
    assert cola["resumen"]["total"] > 0
    assert cola["tareas"] == sorted(
        cola["tareas"], key=lambda t: (-t["urgencia"], t["fecha"] or "9999-12-31",
                                        t["cliente"].lower(), t["titulo"]))
    banco = next(t for t in cola["tareas"] if t["tipo"] == "banco")
    assert banco["origen"] == "checklist" and banco["manual"] is True
    assert any(t["tipo"] == "iva_vencido" and t["urgencia"] == 3 for t in cola["tareas"])


def test_avisos_vencimientos(control):
    from contabilidad import estudio, honorarios
    e = empresas.crear(control, "Aurora SA", "80017726-6")   # RUC term. 6 -> IVA vence día 19
    honorarios.plan_set(control, e["slug"], 1_000_000)

    a = estudio.avisos(control, hoy="2026-09-25")   # IVA de agosto ya vencido
    tipos = {x["tipo"] for x in a["avisos"]}
    assert "iva_vencido" in tipos and a["criticos"] >= 1
    assert "honorario_sin_generar" in tipos

    # si se marca el IVA como presentado, deja de avisar
    from contabilidad import vencimientos
    vencimientos.marcar(control, e["slug"], "iva_f120", "2026-08", {"presentado": True})
    a2 = estudio.avisos(control, hoy="2026-09-25")
    assert not any(x["tipo"] == "iva_vencido" for x in a2["avisos"])


def test_notificaciones_email(control):
    from contabilidad import notificaciones, config
    empresas.crear(control, "Aurora SA", "80017726-6")

    r = notificaciones.enviar_avisos(control, forzar=True)
    assert r["enviado"] is False and "Falta configurar" in r["motivo"]

    config.set(control, "avisos_email_activo", "0")
    assert notificaciones.enviar_avisos(control)["motivo"].startswith("Los recordatorios")

    config.set(control, "smtp_host", "smtp.invalid.local")
    config.set(control, "smtp_from", "x@x.com")
    config.set(control, "avisos_email_a", "dest@x.com, otro@x.com")
    r2 = notificaciones.enviar_avisos(control, forzar=True)
    assert r2["enviado"] is False and "SMTP" in r2["motivo"]   # falla la conexión, no revienta

    av = {"hoy": "2026-09-01", "total": 1, "criticos": 1,
          "avisos": [{"cliente": "X", "texto": "IVA vencido", "fecha": "2026-08-19", "urgencia": 3}]}
    texto, html = notificaciones._cuerpo(av)
    assert "IVA vencido" in texto and "<table" in html


def test_eliminar_borra_la_base(control):
    """`eliminar()` borra el almacenamiento de la empresa: un archivo .db en
    SQLite, una base `_e_<slug>` en PostgreSQL."""
    import contabilidad.db as _db
    e = empresas.crear(control, "Temporal")
    slug = e["slug"]

    def base_existe():
        dsn = _db.url_postgres()
        if not dsn:
            return _db.ruta_empresa_sqlite(slug).exists()
        import psycopg
        adm = psycopg.connect(_db._dsn_con_db(dsn, "postgres"), autocommit=True)
        try:
            return adm.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s",
                (f"{_db._nombre_db(dsn)}_e_{slug}",)).fetchone() is not None
        finally:
            adm.close()

    assert base_existe()
    empresas.eliminar(control, slug)
    assert empresas.listar(control) == []
    assert not base_existe()


def test_empresa_nueva_no_hereda_un_archivo_sobrante(control):
    """Regresión (SQLite): si quedaba <slug>.db de una empresa borrada a medias,
    la empresa nueva con el mismo nombre arrancaba con los datos de la vieja."""
    import contabilidad.db as _db
    if _db.url_postgres():
        pytest.skip("caso SQLite; PostgreSQL ya tira la base residual")
    from contabilidad import terceros
    slug = empresas.crear(control, "Reciclada")["slug"]
    c = _db.conectar_empresa(slug)
    terceros.crear(c, "CLIENTE", "Cliente de la vieja")
    c.close()
    # se borra del directorio pero el archivo queda
    control.execute("DELETE FROM empresa WHERE slug = ?", (slug,))
    control.commit()
    assert _db.ruta_empresa_sqlite(slug).exists()
    slug2 = empresas.crear(control, "Reciclada")["slug"]
    assert slug2 == slug
    c = _db.conectar_empresa(slug2)
    assert c.execute("SELECT COUNT(*) FROM tercero WHERE nombre = 'Cliente de la vieja'").fetchone()[0] == 0
    c.close()


def test_bases_de_empresa_van_al_lado_de_la_base_de_control(control, tmp_path):
    import contabilidad.db as _db
    if _db.url_postgres():
        pytest.skip("caso SQLite")
    assert _db.dir_empresas() == tmp_path / "empresas"
