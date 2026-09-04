"""LimiteIP aplicado a un endpoint real: /auth/login responde 429 tras
superar el máximo de solicitudes por IP (más allá del bloqueo por usuario,
que es un mecanismo aparte — ver test_seguridad.py)."""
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
    monkeypatch.setenv("CONTABILIDAD_DB", str(tmp_path / "rl.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from contabilidad import conectar, inicializar, seguridad, ratelimit
    from contabilidad import db as _db
    _db._INICIALIZADAS.clear()
    ratelimit.reiniciar()
    c = conectar(); inicializar(c)
    seguridad.crear_usuario(c, "u1", "U", "clave-larga-123", rol="AUDITOR", actor="setup")
    c.commit(); c.close()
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
