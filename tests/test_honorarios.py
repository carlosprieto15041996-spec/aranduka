"""Honorarios del estudio: plan mensual, generación y cobro."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import honorarios, empresas
from contabilidad.db import conectar, inicializar

# empresas.crear() siembra una base por empresa (RAIZ en tmp_path, SQLite);
# en PostgreSQL cada una viviría en una base `_e_<slug>` real, que esta
# fixture no arma — se skippea en vez de fingir que corrió sobre Postgres
# (ver el mismo comentario en test_empresas.py).
_PG = os.environ.get("ARANDUKA_TEST_PG") == "1" and os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(bool(_PG), reason="usa una base SQLite por empresa (RAIZ en tmp_path)")


@pytest.fixture
def control(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CONTABILIDAD_DB", str(tmp_path / "control.db"))
    monkeypatch.setattr("contabilidad.db.RAIZ", tmp_path)
    from contabilidad import db as _db
    _db._INICIALIZADAS.clear()
    c = conectar(); inicializar(c)
    yield c
    c.close()


def test_plan_y_generacion(control):
    a = empresas.crear(control, "Aurora SA")
    empresas.crear(control, "Sin Plan SA")
    honorarios.plan_set(control, a["slug"], 1_500_000)

    r = honorarios.generar_mes(control, "2026-08")
    assert r["creados"] == 1                       # solo el que tiene plan
    assert honorarios.generar_mes(control, "2026-08")["creados"] == 0   # idempotente

    hs = honorarios.listar(control, "2026-08")
    assert len(hs) == 1 and hs[0]["monto"] == 1_500_000 and not hs[0]["pagado"]

    honorarios.marcar_pagado(control, hs[0]["id"], "2026-09-05")
    res = honorarios.resumen(control, "2026-08")
    assert res["facturado"] == 1_500_000 and res["cobrado"] == 1_500_000 and res["pendiente"] == 0


def test_tablero_honorarios(control):
    a = empresas.crear(control, "Aurora SA")
    honorarios.plan_set(control, a["slug"], 900_000)
    honorarios.generar_mes(control, "2026-08")
    t = honorarios.tablero(control, "2026-08")
    fila = next(c for c in t["clientes"] if c["slug"] == a["slug"])
    assert fila["plan"] == 900_000 and fila["honorario"]["monto"] == 900_000
