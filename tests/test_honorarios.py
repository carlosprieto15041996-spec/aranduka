"""Honorarios del estudio: plan mensual, generación y cobro.

Usa el fixture `control` compartido de conftest.py (con bases por empresa
reales en el leg de PostgreSQL).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import honorarios, empresas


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
