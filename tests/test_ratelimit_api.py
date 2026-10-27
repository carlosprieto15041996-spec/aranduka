"""LimiteIP aplicado a un endpoint real: /auth/login responde 429 tras
superar el máximo de solicitudes por IP (más allá del bloqueo por usuario,
que es un mecanismo aparte — ver test_seguridad.py)."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# usa el fixture `control` de conftest.py: SQLite temporal, o PostgreSQL real en
# el leg de CI con ARANDUKA_TEST_PG=1 (antes estos tests se salteaban ahí)


@pytest.fixture
def cliente(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import seguridad, ratelimit
    ratelimit.reiniciar()
    c = control
    seguridad.crear_usuario(c, "u1", "U", "clave-larga-123", rol="AUDITOR", actor="setup")
    c.commit()
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        yield cli


def test_login_bloquea_por_ip_tras_el_maximo(cliente):
    # usuarios distintos en cada intento: así el bloqueo por usuario (8 fallos,
    # ver test_seguridad.py) no se dispara y lo único que puede rebotar acá es
    # el límite por IP (30 solicitudes / 5 min, sin importar el resultado)
    for i in range(30):
        r = cliente.post("/auth/login", json={"usuario": f"nadie{i}", "clave": "x"})
        assert r.status_code == 401
    r = cliente.post("/auth/login", json={"usuario": "u1", "clave": "clave-larga-123"})
    assert r.status_code == 429


def test_x_forwarded_for_inventado_no_esquiva_el_limite(cliente):
    """Regresión: el límite tomaba el PRIMER valor de X-Forwarded-For, que lo pone
    el propio cliente -> mandando uno distinto en cada intento no había límite."""
    for i in range(30):
        r = cliente.post("/auth/login", json={"usuario": f"nadie{i}", "clave": "x"},
                         headers={"X-Forwarded-For": f"10.0.0.{i}, 1.2.3.4",
                                  "CF-Connecting-IP": "1.2.3.4"})
        assert r.status_code == 401
    r = cliente.post("/auth/login", json={"usuario": "u1", "clave": "clave-larga-123"},
                     headers={"X-Forwarded-For": "10.9.9.9, 1.2.3.4", "CF-Connecting-IP": "1.2.3.4"})
    assert r.status_code == 429


def test_proxy_saltos_toma_la_ip_que_agrego_el_proxy(cliente, monkeypatch):
    monkeypatch.setenv("ARANDUKA_PROXY_SALTOS", "1")
    for i in range(30):
        cliente.post("/auth/login", json={"usuario": f"nadie{i}", "clave": "x"},
                     headers={"X-Forwarded-For": f"10.0.0.{i}, 5.6.7.8"})
    r = cliente.post("/auth/login", json={"usuario": "u1", "clave": "clave-larga-123"},
                     headers={"X-Forwarded-For": "10.9.9.9, 5.6.7.8"})
    assert r.status_code == 429


def test_x_forwarded_for_solo_no_esquiva_el_limite(cliente):
    """Sin CF-Connecting-IP ni ARANDUKA_PROXY_SALTOS se tomaba el primer
    X-Forwarded-For, que lo inventa el cliente: ahora se usa la conexión."""
    for i in range(30):
        cliente.post("/auth/login", json={"usuario": f"nadie{i}", "clave": "x"},
                     headers={"X-Forwarded-For": f"10.0.0.{i}"})
    r = cliente.post("/auth/login", json={"usuario": "u1", "clave": "clave-larga-123"},
                     headers={"X-Forwarded-For": "10.9.9.9"})
    assert r.status_code == 429


def test_cf_connecting_ip_se_puede_desconfiar(cliente, monkeypatch):
    """Fuera de Cloudflare (p. ej. Northflank) el cliente puede mandar su propio
    CF-Connecting-IP: con ARANDUKA_CONFIAR_CF=0 se ignora."""
    monkeypatch.setenv("ARANDUKA_CONFIAR_CF", "0")
    for i in range(30):
        cliente.post("/auth/login", json={"usuario": f"nadie{i}", "clave": "x"},
                     headers={"CF-Connecting-IP": f"10.0.0.{i}"})
    r = cliente.post("/auth/login", json={"usuario": "u1", "clave": "clave-larga-123"},
                     headers={"CF-Connecting-IP": "10.9.9.9"})
    assert r.status_code == 429
