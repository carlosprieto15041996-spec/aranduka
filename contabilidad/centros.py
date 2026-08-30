"""Centros de costo: clasificación analítica de los movimientos.

Cada línea de asiento puede llevar un `centro` (código de centro de costo). Los
informes analíticos agrupan ingresos y gastos por centro sin afectar la
contabilidad general.
"""
from __future__ import annotations

import sqlite3
from datetime import date

from .db import auditar


class ErrorCentro(Exception):
    pass


def crear(con: sqlite3.Connection, codigo: str, nombre: str, usuario: str = "sistema") -> None:
    try:
        con.execute("INSERT INTO centro_costo (codigo, nombre) VALUES (?, ?)", (codigo, nombre))
    except sqlite3.IntegrityError as e:
        raise ErrorCentro(f"Centro de costo duplicado o inválido: {e}") from e
    auditar(con, "crear", "centro_costo", codigo, nombre, usuario)
    con.commit()


def listar(con: sqlite3.Connection, solo_activos: bool = True) -> list[dict]:
    sql = "SELECT * FROM centro_costo"
    if solo_activos:
        sql += " WHERE activo = 1"
    return [dict(r) for r in con.execute(sql + " ORDER BY codigo")]


def _rango(desde, hasta):
    return desde or "0000-01-01", hasta or date.today().isoformat()


def resultado_por_centro(con: sqlite3.Connection, desde: str | None = None,
                         hasta: str | None = None) -> dict:
    """Ingresos, gastos y resultado por centro de costo (líneas sin centro = 'SIN ASIGNAR')."""
    d, h = _rango(desde, hasta)
    filas = con.execute(
        "SELECT COALESCE(m.centro_costo, 'SIN ASIGNAR') AS centro, c.naturaleza, "
        "SUM(m.haber - m.debe) AS neto "
        "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
        "JOIN cuenta c ON c.codigo = m.cuenta "
        "WHERE a.anulado = 0 AND a.fecha BETWEEN ? AND ? AND c.naturaleza IN ('INGRESO','GASTO') "
        "GROUP BY centro, c.naturaleza", (d, h),
    ).fetchall()

    nombres = {r["codigo"]: r["nombre"] for r in con.execute("SELECT codigo, nombre FROM centro_costo")}
    acc: dict[str, dict] = {}
    for f in filas:
        a = acc.setdefault(f["centro"], {"centro": f["centro"],
                                         "nombre": nombres.get(f["centro"], f["centro"]),
                                         "ingresos": 0.0, "gastos": 0.0})
        if f["naturaleza"] == "INGRESO":
            a["ingresos"] = round(a["ingresos"] + f["neto"], 2)
        else:
            a["gastos"] = round(a["gastos"] - f["neto"], 2)
    for a in acc.values():
        a["resultado"] = round(a["ingresos"] - a["gastos"], 2)
    total = {
        "ingresos": round(sum(a["ingresos"] for a in acc.values()), 2),
        "gastos": round(sum(a["gastos"] for a in acc.values()), 2),
    }
    total["resultado"] = round(total["ingresos"] - total["gastos"], 2)
    return {"desde": d, "hasta": h,
            "centros": sorted(acc.values(), key=lambda x: x["centro"]),
            "total": total}


def detalle_centro(con: sqlite3.Connection, centro: str, desde: str | None = None,
                   hasta: str | None = None) -> dict:
    d, h = _rango(desde, hasta)
    cond = "m.centro_costo IS NULL" if centro == "SIN ASIGNAR" else "m.centro_costo = ?"
    params = [d, h] if centro == "SIN ASIGNAR" else [centro, d, h]
    movs = con.execute(
        f"SELECT a.fecha, a.concepto, m.cuenta, c.nombre, m.debe, m.haber "
        f"FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
        f"JOIN cuenta c ON c.codigo = m.cuenta "
        f"WHERE a.anulado = 0 AND {cond} AND a.fecha BETWEEN ? AND ? "
        f"ORDER BY a.fecha, a.id", params,
    ).fetchall()
    return {"centro": centro, "desde": d, "hasta": h,
            "movimientos": [dict(m) for m in movs]}
