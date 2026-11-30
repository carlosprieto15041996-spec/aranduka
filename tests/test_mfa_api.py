"""Flujo de MFA (TOTP) de punta a punta por HTTP: activar, loguearse con
código, código incorrecto, desactivación propia y forzada por un ADMIN."""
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
    ratelimit.reiniciar()   # los contadores por IP son globales al proceso: no arrastrar entre tests
    c = control
    seguridad.crear_primer_admin(c, "admin", "Jefa", "clave-larga-123")
    seguridad.crear_usuario(c, "cont", "C", "clave-larga-123", rol="CONTADOR", actor="admin")
    c.commit()
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        def h(u, clave="clave-larga-123", codigo_totp=None):
            body = {"usuario": u, "clave": clave}
            if codigo_totp:
                body["codigo_totp"] = codigo_totp
            r = cli.post("/auth/login", json=body)
            r.raise_for_status()
            return {"Authorization": f"Bearer {r.json()['token']}"}
        cli.h = h
        yield cli


def _codigo(secreto):
    import pyotp
    return pyotp.TOTP(secreto).now()


def test_activar_mfa_y_loguearse_con_codigo(cliente):
    tok = cliente.h("cont")
    r = cliente.post("/auth/mfa/iniciar", headers=tok)
    assert r.status_code == 200 and r.json()["otpauth_uri"].startswith("otpauth://")
    secreto = r.json()["secreto"]
    # con código erróneo no confirma
    assert cliente.post("/auth/mfa/confirmar", headers=tok, json={"codigo": "000000"}).status_code == 400
    assert cliente.post("/auth/mfa/confirmar", headers=tok, json={"codigo": _codigo(secreto)}).status_code == 200
    # ahora el login sin código queda pendiente de MFA (401 + mfa_requerido)
    r = cliente.post("/auth/login", json={"usuario": "cont", "clave": "clave-larga-123"})
    assert r.status_code == 401 and r.json()["mfa_requerido"] is True
    # con código correcto entra
    tok2 = cliente.h("cont", codigo_totp=_codigo(secreto))
    assert cliente.get("/auth/me", headers=tok2).status_code == 200


def test_admin_puede_forzar_desactivacion_de_otro(cliente):
    tok_cont = cliente.h("cont")
    secreto = cliente.post("/auth/mfa/iniciar", headers=tok_cont).json()["secreto"]
    cliente.post("/auth/mfa/confirmar", headers=tok_cont, json={"codigo": _codigo(secreto)})
    uid = next(u["id"] for u in cliente.get("/usuarios", headers=cliente.h("admin")).json()
              if u["usuario"] == "cont")
    tok_admin = cliente.h("admin")
    assert cliente.put(f"/usuarios/{uid}/mfa", headers=tok_admin).status_code == 200
    # recupera el acceso solo con contraseña
    assert cliente.h("cont")


def test_mfa_iniciar_exige_estar_logueado(cliente):
    assert cliente.post("/auth/mfa/iniciar").status_code == 401


def test_totp_activo_en_auth_me_y_en_usuarios(cliente):
    tok_cont = cliente.h("cont")
    tok_admin = cliente.h("admin")
    # antes de activar: totp_activo en falso en /auth/me y en GET /usuarios
    assert cliente.get("/auth/me", headers=tok_cont).json()["totp_activo"] is False
    fila = next(u for u in cliente.get("/usuarios", headers=tok_admin).json() if u["usuario"] == "cont")
    assert fila["totp_activo"] is False
    # activa el MFA de "cont"
    secreto = cliente.post("/auth/mfa/iniciar", headers=tok_cont).json()["secreto"]
    r = cliente.post("/auth/mfa/confirmar", headers=tok_cont, json={"codigo": _codigo(secreto)})
    assert r.status_code == 200
    # después de activar: totp_activo en verdadero en ambos lugares
    tok_cont2 = cliente.h("cont", codigo_totp=_codigo(secreto))
    assert cliente.get("/auth/me", headers=tok_cont2).json()["totp_activo"] is True
    fila = next(u for u in cliente.get("/usuarios", headers=tok_admin).json() if u["usuario"] == "cont")
    assert fila["totp_activo"] is True
    # se autoservicio-desactiva y vuelve a falso
    assert cliente.post("/auth/mfa/desactivar", headers=tok_cont2,
                        json={"codigo": _codigo(secreto)}).status_code == 200
    assert cliente.get("/auth/me", headers=tok_cont2).json()["totp_activo"] is False
    fila = next(u for u in cliente.get("/usuarios", headers=tok_admin).json() if u["usuario"] == "cont")
    assert fila["totp_activo"] is False


def test_desactivar_mfa_exige_codigo(cliente):
    """Regresión: con una sesión abierta (p. ej. robada) se apagaba el MFA sin
    código, y también generando un QR nuevo con /auth/mfa/iniciar."""
    tok = cliente.h("cont")
    secreto = cliente.post("/auth/mfa/iniciar", headers=tok).json()["secreto"]
    cliente.post("/auth/mfa/confirmar", headers=tok, json={"codigo": _codigo(secreto)})
    tok2 = cliente.h("cont", codigo_totp=_codigo(secreto))
    assert cliente.post("/auth/mfa/desactivar", headers=tok2, json={"codigo": "000000"}).status_code == 400
    assert cliente.post("/auth/mfa/desactivar", headers=tok2, json={}).status_code == 422
    assert cliente.post("/auth/mfa/iniciar", headers=tok2).status_code == 400
    assert cliente.get("/auth/me", headers=tok2).json()["totp_activo"] is True
