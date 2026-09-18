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


def test_aging_honorarios_emitidos_sin_cobrar(control):
    a = empresas.crear(control, "Aging SA")
    honorarios.plan_set(control, a["slug"], 1_000_000)
    honorarios.generar_mes(control, "2026-06")
    hs = honorarios.listar(control, "2026-06")
    honorarios.marcar_emitido(control, hs[0]["id"], numero="001-001-0000001")
    # marcar_emitido pone la fecha_emision de HOY; se fuerza a una fecha vieja
    # para poder probar el tramo de antigüedad sin depender del reloj real
    control.execute("UPDATE honorario SET fecha_emision = ? WHERE id = ?",
                    ("2026-05-01", hs[0]["id"]))
    control.commit()
    r = honorarios.aging(control, a_fecha="2026-07-15")   # 75 días de emitido -> tramo 61-90
    assert r["por_tramo"]["61-90"] == 1_000_000
    assert r["total"] == 1_000_000
    assert r["honorarios"][0]["tramo"] == "61-90"

    honorarios.marcar_pagado(control, hs[0]["id"], "2026-07-16")
    r2 = honorarios.aging(control, a_fecha="2026-07-20")
    assert r2["total"] == 0   # ya cobrado: sale del aging


def test_tablero_honorarios(control):
    a = empresas.crear(control, "Aurora SA")
    honorarios.plan_set(control, a["slug"], 900_000)
    honorarios.generar_mes(control, "2026-08")
    t = honorarios.tablero(control, "2026-08")
    fila = next(c for c in t["clientes"] if c["slug"] == a["slug"])
    assert fila["plan"] == 900_000 and fila["honorario"]["monto"] == 900_000
