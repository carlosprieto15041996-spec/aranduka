"""Cabeceras de seguridad HTTP en todas las respuestas."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from api import main


def test_cabeceras_en_respuesta_ok():
    with TestClient(main.app) as c:
        r = c.get("/version")
        assert r.status_code == 200
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert "referrer-policy" in r.headers


def test_cabeceras_tambien_en_401(monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    with TestClient(main.app) as c:
        r = c.get("/facturas")            # sin token -> 401
        assert r.status_code == 401
        assert r.headers["x-content-type-options"] == "nosniff"       # igual lleva cabeceras
        assert "content-security-policy" in r.headers


def test_docs_sin_csp_estricta():
    with TestClient(main.app) as c:
        r = c.get("/docs")
        assert r.status_code == 200
        assert "content-security-policy" not in r.headers   # Swagger carga de un CDN
        assert r.headers["x-content-type-options"] == "nosniff"
