"""Autorización por endpoint: Depends(Perm("...")) + chequeo de arranque."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_PG = os.environ.get("ARANDUKA_TEST_PG") == "1" and os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(bool(_PG), reason="usa una base SQLite temporal dedicada")


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    monkeypatch.setenv("CONTABILIDAD_DB", str(tmp_path / "perm.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from contabilidad import conectar, inicializar, seguridad, ratelimit
    from contabilidad import db as _db
    _db._INICIALIZADAS.clear()
    ratelimit.reiniciar()   # los contadores por IP son globales al proceso: no arrastrar entre tests
    c = conectar(); inicializar(c)
    seguridad.crear_primer_admin(c, "admin", "Jefa", "clave-larga-123")
    seguridad.crear_usuario(c, "cont", "C", "clave-larga-123", rol="CONTADOR", actor="admin")
    seguridad.crear_usuario(c, "teso", "T", "clave-larga-123", rol="TESORERO", actor="admin")
    c.commit(); c.close()
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        def h(u):
            t = cli.post("/auth/login", json={"usuario": u, "clave": "clave-larga-123"}).json()["token"]
            return {"Authorization": f"Bearer {t}"}
        cli.h = h
        yield cli


def test_permiso_se_exige_por_endpoint(cliente):
    # CONTADOR tiene 'asiento.crear' -> no rebota por permiso (sí por validación)
    assert cliente.post("/asientos", headers=cliente.h("cont"),
                        json={"fecha": "2026-01-01", "concepto": "x", "lineas": []}).status_code != 403
    # ...pero NO tiene 'nomina.pagar'
    r = cliente.post("/nominas/1/pagar?fecha=2026-01-05", headers=cliente.h("cont"))
    assert r.status_code == 403 and "nomina.pagar" in r.json()["detail"]
    # TESORERO al revés
    assert cliente.post("/asientos", headers=cliente.h("teso"),
                        json={"fecha": "2026-01-01", "concepto": "x", "lineas": []}).status_code == 403
    assert cliente.post("/documentos/1/aplicar", headers=cliente.h("teso"),
                        json={"importe": 1, "fecha": "2026-01-01"}).status_code != 403


def test_sin_token_es_401(cliente):
    assert cliente.post("/asientos", json={}).status_code == 401
    assert cliente.get("/dashboard").status_code == 401


def test_token_por_query_string_acotado_a_descargas(cliente):
    # antes, ?token= en la URL servía para CUALQUIER GET (amplía la
    # exposición del token vía logs/historial/Referer sin necesidad) — ahora
    # solo las rutas que de verdad lo necesitan (imágenes, sin fetch) lo aceptan
    tok = cliente.h("admin")["Authorization"].split(" ")[1]
    assert cliente.get(f"/dashboard?token={tok}").status_code == 401
    assert cliente.get(f"/facturas-imagen/nada.png?token={tok}").status_code != 401


def test_rutas_abiertas_no_piden_permiso(cliente):
    assert cliente.get("/version").status_code == 200
    assert cliente.get("/config/publico").status_code == 200


def test_toda_ruta_tiene_control_de_permiso():
    """El chequeo de arranque: ninguna ruta sin Depends(Perm(...))."""
    from fastapi.routing import APIRoute
    from api import main
    faltan = []
    for route in main.app.routes:
        if not isinstance(route, APIRoute):
            continue
        p = route.path
        if p == "/" or any(p == a or p.startswith(a + "/") for a in main._ABIERTAS + main._SIN_DB):
            continue
        deps = getattr(route.dependant, "dependencies", [])
        if not any(getattr(getattr(d, "call", None), "_aranduka_perm", None) for d in deps):
            faltan.append(f"{route.methods} {p}")
    assert not faltan, f"rutas sin permiso: {faltan}"


def test_perm_rechaza_permiso_inexistente():
    from api.main import Perm
    with pytest.raises(RuntimeError):
        Perm("permiso.que.no.existe")


def test_csc_no_es_publico(cliente):
    """Regresión: el CSC (con el que la SET valida el QR de las facturas
    electrónicas) salía en /config/publico, que responde sin login."""
    assert cliente.put("/parametros/fe_csc?valor=ABCD1234EFGH5678",
                       headers=cliente.h("admin")).status_code == 200
    assert "fe_csc" not in cliente.get("/config/publico").json()
    # quien puede editarlo lo ve (pantalla de factura electrónica); el resto no
    assert cliente.get("/parametros", headers=cliente.h("cont")).json()["fe_csc"] == "ABCD1234EFGH5678"
    assert "fe_csc" not in cliente.get("/parametros", headers=cliente.h("teso")).json()
