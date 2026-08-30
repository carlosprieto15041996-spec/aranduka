import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import config, seguridad


def test_seguridad_por_env(con, monkeypatch):
    assert config.seguridad_activa(con) is False
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    assert config.seguridad_activa(con) is True


def test_necesita_setup_y_primer_admin(con, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    assert seguridad.necesita_setup(con) is True

    uid = seguridad.crear_primer_admin(con, "admin", "Jefa", "clave-larga-123")
    assert uid and seguridad.necesita_setup(con) is False
    assert seguridad.login(con, "admin", "clave-larga-123")["token"]

    with pytest.raises(seguridad.ErrorSeguridad):
        seguridad.crear_primer_admin(con, "otro", "X", "otra-clave-123")


def test_primer_admin_rechaza_clave_corta(con):
    with pytest.raises(seguridad.ErrorSeguridad):
        seguridad.crear_primer_admin(con, "admin", "X", "corta")


def test_setup_no_disponible_con_usuarios(con):
    seguridad.crear_usuario(con, "u1", "Uno", "clave-larga-123", rol="CONTADOR")
    assert seguridad.necesita_setup(con) is False       # ya hay un usuario
