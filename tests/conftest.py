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

    def _drop_bases_empresa(pg, base):
        """Borra las bases `<base>_e_*` (una por empresa) que haya en el server."""
        for (nombre,) in pg.execute(
                "SELECT datname FROM pg_database WHERE datname LIKE %s",
                (f"{base}_e_%",)).fetchall():
            pg.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                       "WHERE datname = %s AND pid <> pg_backend_pid()", (nombre,))
            pg.execute(f'DROP DATABASE IF EXISTS "{nombre}" WITH (FORCE)')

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

    @pytest.fixture
    def control():
        """Base de control aislada + las bases por empresa (`_e_<slug>`) reales
        de PostgreSQL, creadas y borradas de verdad por cada test."""
        from contabilidad import ratelimit
        url = os.environ["DATABASE_URL"]
        base = _db._nombre_db(url)
        _db.cerrar_pool()
        ratelimit.reiniciar()
        pg = psycopg.connect(_db._dsn_con_db(url, "postgres"), autocommit=True)
        _drop_bases_empresa(pg, base)                  # limpiar restos de una corrida anterior
        adm = psycopg.connect(url, autocommit=True)
        adm.execute("DROP SCHEMA IF EXISTS public CASCADE")
        adm.execute("CREATE SCHEMA public")
        adm.close()
        _db._INICIALIZADAS.clear()
        c = conectar()
        inicializar(c)
        yield c
        c.close()
        _db.cerrar_pool()
        _drop_bases_empresa(pg, base)                  # limpiar lo que creó el test
        pg.close()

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

    @pytest.fixture
    def control(tmp_path, monkeypatch):
        """Base de control aislada + carpeta de bases de empresa (un archivo
        SQLite por empresa) dentro de tmp."""
        from contabilidad import db as _db, ratelimit
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("CONTABILIDAD_DB", str(tmp_path / "control.db"))
        monkeypatch.setattr("contabilidad.db.RAIZ", tmp_path)
        _db._INICIALIZADAS.clear()
        ratelimit.reiniciar()
        c = conectar()
        inicializar(c)
        yield c
        c.close()
