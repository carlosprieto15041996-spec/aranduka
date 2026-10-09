"""Latidos de los trabajos diarios: si el backup o los recordatorios dejan de
correr (p. ej. GitHub Actions frenado por facturación), la app lo nota."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import config, salud


def test_sin_latidos_no_alarma(control):
    filas = salud.estado(control)
    assert [f["trabajo"] for f in filas] == ["backup"]       # avisos apagados: no se espera
    assert filas[0]["ok"] is None and salud.problemas(control) == []


def test_latido_viejo_es_problema(control, monkeypatch):
    salud.registrar_latido(control, "backup")
    assert salud.problemas(control) == []
    en_dos_dias = datetime.now(timezone.utc) + timedelta(hours=48)
    probs = salud.problemas(control, en_dos_dias)
    assert len(probs) == 1 and "copia de seguridad" in probs[0].lower()
    # avisos activados y sin latido nunca: todavía sin datos, no alarma
    config.set(control, "avisos_email_activo", "1")
    assert len(salud.problemas(control, en_dos_dias)) == 1


def test_alerta_por_correo_una_vez_por_dia(control, monkeypatch):
    from contabilidad import notificaciones
    enviados = []
    monkeypatch.setattr(notificaciones, "enviar_correo",
                        lambda con, asunto, html: enviados.append(asunto) or {"enviado": True})
    salud.registrar_latido(control, "backup")
    luego = datetime.now(timezone.utc) + timedelta(hours=40)
    assert salud.alertar(control, luego)["enviado"]
    assert not salud.alertar(control, luego)["enviado"]        # mismo día: no repite
    assert len(enviados) == 1


def test_trabajo_desconocido(control):
    with pytest.raises(ValueError):
        salud.registrar_latido(control, "otra-cosa")


@pytest.fixture
def api(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    monkeypatch.setenv("ARANDUKA_CRON_TOKEN", "tok-cron-de-prueba")
    from contabilidad import seguridad
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    control.commit()
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        t = cli.post("/auth/login", json={"usuario": "admin", "clave": "clave-larga-123"}).json()["token"]
        cli.adm = {"Authorization": f"Bearer {t}"}
        yield cli


def test_api_latido_y_salud(api):
    assert api.post("/cron/latido/backup").status_code == 401
    assert api.post("/cron/latido/backup", headers={"X-Cron-Token": "otro"}).status_code == 401
    assert api.post("/cron/latido/nada", headers={"X-Cron-Token": "tok-cron-de-prueba"}).status_code == 404
    r = api.post("/cron/latido/backup", headers={"X-Cron-Token": "tok-cron-de-prueba"})
    assert r.status_code == 200 and r.json()["latido"]
    est = api.get("/estudio/salud", headers=api.adm).json()
    assert est["problemas"] == [] and est["trabajos"][0]["ok"] is True
    s = api.get("/salud")                                    # sin login, toca la base
    assert s.status_code == 200 and s.json()["base"] == "ok"
