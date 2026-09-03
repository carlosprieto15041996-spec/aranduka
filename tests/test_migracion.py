"""Migración de datos entre dos bases PostgreSQL. Solo corre con ARANDUKA_TEST_PG=1."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_PG = os.environ.get("ARANDUKA_TEST_PG") == "1" and os.environ.get("DATABASE_URL")

pytestmark = pytest.mark.skipif(not _PG, reason="requiere PostgreSQL (ARANDUKA_TEST_PG=1)")


def test_migrar_db_roundtrip(con):
    """Siembra la base de tests (origen), migra a una 2ª base y compara."""
    import psycopg

    from contabilidad import asientos, reportes, seguridad
    from contabilidad.asientos import Linea
    from contabilidad.db import cerrar_pool
    from scripts import migrar_db

    src_url = os.environ["DATABASE_URL"]
    dst_url = src_url.rsplit("/", 1)[0] + "/aranduka_mig_test"

    def _drop(adm):
        adm.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = 'aranduka_mig_test' AND pid <> pg_backend_pid()")
        adm.execute("DROP DATABASE IF EXISTS aranduka_mig_test")

    cerrar_pool()
    adm = psycopg.connect(src_url.rsplit("/", 1)[0] + "/postgres", autocommit=True)
    _drop(adm)
    adm.execute("CREATE DATABASE aranduka_mig_test")
    adm.close()

    # datos en el origen (el fixture `con` ya trae esquema + plan + ejercicios)
    asientos.registrar(con, "2026-01-02", "aporte", [Linea("5720", debe=500), Linea("1000", haber=500)])
    seguridad.crear_usuario(con, "admin", "Jefa", "clave-larga-123", rol="ADMIN")
    con.commit()

    try:
        rc = migrar_db.main(["--desde", src_url, "--hacia", dst_url])
        assert rc == 0
        os.environ["DATABASE_URL"] = dst_url
        from contabilidad import conectar
        d = conectar()
        assert reportes.balance_comprobacion(d)["cuadra"]
        assert seguridad.login(d, "admin", "clave-larga-123")["token"]
        assert seguridad.verificar_auditoria(d)["integra"]
        nuevo = asientos.registrar(d, "2026-03-01", "post", [Linea("5720", debe=1), Linea("1000", haber=1)])
        assert nuevo > 1                     # la secuencia de id se reajustó
        d.close()
    finally:
        os.environ["DATABASE_URL"] = src_url
        cerrar_pool()
        adm = psycopg.connect(src_url.rsplit("/", 1)[0] + "/postgres", autocommit=True)
        _drop(adm)
        adm.close()
