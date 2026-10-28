"""Primer administrador (/auth/setup): con ARANDUKA_SETUP_TOKEN definido, el
que llegue primero a un despliegue nuevo no puede quedarse con el ADMIN sin
conocer ese código."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def cliente(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import ratelimit
    ratelimit.reiniciar()
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        yield cli


ALTA = {"usuario": "admin", "nombre": "A", "clave": "clave-larga-123"}


def test_sin_codigo_configurado_el_setup_sigue_abierto(cliente, monkeypatch):
    monkeypatch.delenv("ARANDUKA_SETUP_TOKEN", raising=False)
    assert cliente.get("/auth/necesita-setup").json() == {"setup": True, "pide_codigo": False}
    assert cliente.post("/auth/setup", json=ALTA).status_code == 201


def test_con_codigo_configurado_hay_que_mandarlo(cliente, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SETUP_TOKEN", "codigo-secreto-1")
    assert cliente.get("/auth/necesita-setup").json()["pide_codigo"] is True
    assert cliente.post("/auth/setup", json=ALTA).status_code == 403
    assert cliente.post("/auth/setup", json={**ALTA, "codigo_setup": "otro"}).status_code == 403
    r = cliente.post("/auth/setup", json={**ALTA, "codigo_setup": "codigo-secreto-1"})
    assert r.status_code == 201 and r.json()["token"]
    # ya hay un usuario: un segundo setup rebota aunque traiga el código
    assert cliente.post("/auth/setup", json={**ALTA, "usuario": "otro",
                                            "codigo_setup": "codigo-secreto-1"}).status_code == 400


def test_contador_no_toca_parametros_del_servidor(control, cliente):
    """smtp_*, avisos_*, ruc_lookup_* y seguridad_activa son del servidor: un
    CONTADOR podía redirigir los correos o la consulta de RUC a otro lado."""
    from contabilidad import seguridad
    seguridad.crear_usuario(control, "conta", "C", "clave-larga-456", rol="CONTADOR")
    control.commit()
    tok = cliente.post("/auth/login", json={"usuario": "conta", "clave": "clave-larga-456"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    for clave in ("smtp_host", "avisos_email_a", "ruc_lookup_url", "seguridad_activa"):
        r = cliente.put(f"/parametros/{clave}", params={"valor": "x"}, headers=h)
        assert r.status_code == 403, clave


def test_diagnostico_ocr_ya_no_es_publico(cliente):
    # antes vivía en /salud/ocr (abierto) y mostraba qué claves de IA estaban cargadas
    assert cliente.get("/salud/ocr").status_code == 404
    assert cliente.get("/estudio/diagnostico-ocr").status_code == 401


def test_favicon_existe(cliente):
    r = cliente.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_datos_absurdos_dan_422_y_no_500(cliente, monkeypatch):
    from contabilidad import empresas
    from contabilidad.db import conectar
    monkeypatch.delenv("ARANDUKA_SETUP_TOKEN", raising=False)
    tok = cliente.post("/auth/setup", json=ALTA).json()["token"]
    c = conectar()
    slug = empresas.crear(c, "Validaciones")["slug"]
    c.close()
    h = {"Authorization": f"Bearer {tok}", "X-Empresa": slug}
    assert cliente.post("/terceros", headers=h, json={"tipo": "CLIENTE", "nombre": ""}).status_code == 422
    r = cliente.post("/terceros", headers=h, json={"tipo": "CLIENTE", "nombre": "Ok"})
    assert r.status_code in (200, 201), r.text
    tid = r.json()["id"] if isinstance(r.json(), dict) else r.json()
    fac = {"tipo": "VENTA", "tercero_id": tid, "numero": "001-001-0000001", "fecha": "2026-01-10",
           "items": [{"descripcion": "x", "precio_unitario": 1e300}]}
    assert cliente.post("/facturas", headers=h, json=fac).status_code == 422
    fac["items"] = [{"descripcion": "x", "precio_unitario": 1000, "cantidad": 0}]
    assert cliente.post("/facturas", headers=h, json=fac).status_code == 422


def test_subida_enorme_da_413(cliente, monkeypatch):
    from api import main
    monkeypatch.delenv("ARANDUKA_SETUP_TOKEN", raising=False)
    tok = cliente.post("/auth/setup", json=ALTA).json()["token"]
    from contabilidad import empresas
    from contabilidad.db import conectar
    c = conectar()
    slug = empresas.crear(c, "Subidas")["slug"]
    c.close()
    h = {"Authorization": f"Bearer {tok}", "X-Empresa": slug}
    grande = b"a;b\n" * (6 * 1024 * 1024)        # ~24 MB > 20 MB
    r = cliente.post("/importar/terceros", headers=h, files={"archivo": ("x.csv", grande, "text/csv")})
    assert r.status_code == 413
