"""Traducción SQLite -> PostgreSQL. Son funciones puras: no necesitan una base."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_PG = bool(os.environ.get("ARANDUKA_TEST_PG") == "1" and os.environ.get("DATABASE_URL"))

from contabilidad.db import ESQUEMA, _a_postgres, _traducir, _TABLAS_ID


def test_marcadores_y_like():
    sql, add_id = _traducir("SELECT * FROM cuenta WHERE codigo LIKE '57%' AND activa = ?", True)
    assert "%s" in sql and "?" not in sql
    assert "'57%%'" in sql          # el % literal se escapa para psycopg
    assert add_id is False


def test_sin_params_no_escapa():
    sql, _ = _traducir("SELECT codigo FROM cuenta WHERE codigo LIKE '57%'", False)
    assert "'57%'" in sql and "%%" not in sql


def test_returning_id_en_tablas_con_id():
    sql, add_id = _traducir("INSERT INTO asiento (fecha, concepto) VALUES (?, ?)", True)
    assert add_id is True and sql.rstrip().endswith("RETURNING id")


def test_parametro_no_lleva_returning():
    assert "parametro" not in _TABLAS_ID
    sql, add_id = _traducir("INSERT INTO parametro (clave, valor) VALUES (?, ?)", True)
    assert add_id is False and "RETURNING" not in sql


def test_insert_or_ignore():
    sql, add_id = _traducir("INSERT OR IGNORE INTO parametro (clave, valor) VALUES (?, ?)", True)
    assert "ON CONFLICT DO NOTHING" in sql and "OR IGNORE" not in sql.upper()
    assert add_id is False


def test_datetime_y_round_y_julianday():
    s1, _ = _traducir("UPDATE evento_integracion SET procesado_en = datetime('now') WHERE id = ?", True)
    assert "datetime('now')" not in s1 and "now()" in s1
    s2, _ = _traducir("UPDATE producto SET stock_valor = ROUND(stock_valor + ?, 2) WHERE id = ?", True)
    assert "::numeric" in s2
    s3, _ = _traducir("SELECT CAST(julianday(?) - julianday(d.vencimiento) AS INTEGER) AS x", True)
    assert "::date" in s3 and "julianday" not in s3


def test_migracion_lista_fks():
    from scripts.migrar_db import _fks_del_esquema
    fks = _fks_del_esquema()
    assert len(fks) >= 20
    assert all(f.upper().startswith("ALTER TABLE") and "ADD FOREIGN KEY" in f.upper() for f in fks)
    assert any("REFERENCES ejercicio(id)" in f for f in fks)


def test_cursor_pg_tiene_rowcount():
    # regresión: reimputar() usa .rowcount; el wrapper PG debe exponerlo
    from contabilidad.db import _CursorPG
    assert hasattr(_CursorPG, "rowcount")


def test_esquema_postgres():
    pg = _a_postgres(ESQUEMA.read_text(encoding="utf-8"))
    assert "BIGSERIAL PRIMARY KEY" in pg
    assert "AUTOINCREMENT" not in pg.upper()
    assert "DOUBLE PRECISION" in pg and "REAL" not in pg.replace("DOUBLE PRECISION", "")
    assert "ADD FOREIGN KEY" in pg          # las FK se generan diferidas
    assert "REFERENCES cuenta(codigo)" not in pg.split("ADD FOREIGN KEY")[0]  # no inline


@pytest.mark.skipif(_PG, reason="usa PRAGMA / ALTER DROP COLUMN de SQLite")
def test_migrar_antes_del_ddl(tmp_path, monkeypatch):
    """Una base vieja sin `cuenta_resultado` debe migrar sin romper al reinicializar."""
    from contabilidad import conectar, inicializar
    from contabilidad import db as _db
    p = tmp_path / "vieja.db"
    monkeypatch.setenv("CONTABILIDAD_DB", str(p))
    _db._INICIALIZADAS.clear()
    con = conectar()
    inicializar(con)
    con.execute("ALTER TABLE tercero DROP COLUMN cuenta_resultado")   # simular base pre-1.21
    con.commit()
    inicializar(con)   # no debe lanzar
    cols = {r["name"] for r in con.execute("PRAGMA table_info(tercero)")}
    assert "cuenta_resultado" in cols
    con.close()


@pytest.mark.skipif(_PG, reason="usa PRAGMA de SQLite")
def test_inicializar_reconstruye_una_base_vaciada(tmp_path, monkeypatch):
    """Si la base quedó vacía pero la marca de 'ya inicializada' persiste
    (p. ej. tras recrear una base PostgreSQL con el mismo DSN), inicializar()
    debe rehacer el esquema y sembrar el plan, no saltarse todo."""
    from contabilidad import conectar, inicializar
    from contabilidad import db as _db
    p = tmp_path / "recreada.db"
    monkeypatch.setenv("CONTABILIDAD_DB", str(p))
    _db._INICIALIZADAS.clear()
    con = conectar()
    inicializar(con)
    assert con.execute("SELECT COUNT(*) FROM cuenta").fetchone()[0] > 0
    # vaciar como si la base se hubiera recreado, dejando la marca puesta
    con.executescript("DROP TABLE cuenta; DROP TABLE ejercicio;")
    con.commit()
    inicializar(con, forzar=True)
    assert con.execute("SELECT COUNT(*) FROM cuenta").fetchone()[0] > 0   # plan resembrado
    con.close()
