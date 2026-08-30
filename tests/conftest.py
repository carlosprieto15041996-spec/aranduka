"""Fixtures compartidas.

Por defecto los tests corren sobre **SQLite**: la base se construye una vez por
sesión (esquema + plan de cuentas + ejercicios) y cada test trabaja sobre una copia.

Para correrlos sobre **PostgreSQL** (verificación de portabilidad)::

    set ARANDUKA_TEST_PG=1
    set DATABASE_URL=postgresql://postgres:...@localhost:5432/aranduka_test
    pytest

Cada test recrea el esquema desde cero en ese caso.
"""
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, asientos, cuentas
from contabilidad.plan_base import PLAN_BASE

_PG = os.environ.get("ARANDUKA_TEST_PG") == "1" and os.environ.get("DATABASE_URL")


def _sembrar(c):
    inicializar(c)
    for anio in range(2024, 2029):
        asientos.asegurar_ejercicio(c, anio)
    cuentas.cargar_plan(c, PLAN_BASE)
    c.commit()


if _PG:
    import psycopg

    from contabilidad import db as _db

    @pytest.fixture
    def con():
        url = os.environ["DATABASE_URL"]
        adm = psycopg.connect(url, autocommit=True)
        adm.execute("DROP SCHEMA IF EXISTS public CASCADE")
        adm.execute("CREATE SCHEMA public")
        adm.close()
        _db._INICIALIZADAS.clear()
        c = conectar()
        _sembrar(c)
        yield c
        c.close()

else:

    @pytest.fixture(scope="session")
    def _plantilla_db(tmp_path_factory):
        p = tmp_path_factory.mktemp("plantilla") / "base.db"
        os.environ["CONTABILIDAD_DB"] = str(p)
        c = conectar()
        _sembrar(c)
        c.close()
        return p

    @pytest.fixture
    def con(_plantilla_db, tmp_path):
        destino = tmp_path / "t.db"
        shutil.copy(_plantilla_db, destino)
        os.environ["CONTABILIDAD_DB"] = str(destino)
        c = conectar()
        yield c
        c.close()
