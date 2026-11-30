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
    codigo, nombre = (codigo or "").strip(), (nombre or "").strip()
    if not codigo or not nombre:
        raise ErrorCentro("El código y el nombre del centro son obligatorios")
    if codigo == "SIN ASIGNAR":
        raise ErrorCentro("Ese código está reservado")
    # se pregunta antes de insertar para dar un mensaje claro (el error de la
    # base mostraba el texto crudo de la clave duplicada)
    if con.execute("SELECT 1 FROM centro_costo WHERE codigo = ?", (codigo,)).fetchone():
        raise ErrorCentro(f"Ya existe el centro de costo {codigo}")
    con.execute("INSERT INTO centro_costo (codigo, nombre) VALUES (?, ?)", (codigo, nombre))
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


def validar(con, centro: str | None) -> str | None:
    """Normaliza un código de centro para imputar (None/'' = sin centro) y
    comprueba que exista y esté activo."""
    if not centro:
        return None
    r = con.execute("SELECT activo FROM centro_costo WHERE codigo = ?", (centro,)).fetchone()
    if r is None:
        raise ErrorCentro(f"El centro de costo {centro} no existe")
    if not r["activo"]:
        raise ErrorCentro(f"El centro de costo {centro} está desactivado")
    return centro


def desactivar(con: sqlite3.Connection, codigo: str, activo: bool = False,
               usuario: str = "sistema") -> None:
    """Saca (o vuelve a poner) un centro de la lista para imputar. No se borra:
    sus movimientos y presupuestos siguen en los informes."""
    if con.execute("SELECT 1 FROM centro_costo WHERE codigo = ?", (codigo,)).fetchone() is None:
        raise ErrorCentro(f"El centro de costo {codigo} no existe")
    con.execute("UPDATE centro_costo SET activo = ? WHERE codigo = ?", (int(activo), codigo))
    auditar(con, "activar" if activo else "desactivar", "centro_costo", codigo, "", usuario)
    con.commit()


# ---------------------------------------------------------------- presupuesto
def _periodo_ok(periodo: str) -> str:
    try:
        date.fromisoformat(f"{periodo}-01")
    except (TypeError, ValueError):
        raise ErrorCentro(f"Período inválido: {periodo} (se espera AAAA-MM)") from None
    return periodo


def fijar_presupuesto(con: sqlite3.Connection, centro: str, periodo: str, *,
                      ingresos: float = 0, gastos: float = 0, usuario: str = "sistema",
                      commit: bool = True) -> None:
    """Carga (o reemplaza) lo presupuestado para un centro en un mes."""
    _periodo_ok(periodo)
    if con.execute("SELECT 1 FROM centro_costo WHERE codigo = ?", (centro,)).fetchone() is None:
        raise ErrorCentro(f"El centro de costo {centro} no existe")
    if ingresos < 0 or gastos < 0:
        raise ErrorCentro("Los importes del presupuesto no pueden ser negativos")
    # sin INSERT OR REPLACE (no es portable): actualiza y, si no había, inserta
    n = con.execute("UPDATE presupuesto_centro SET ingresos = ?, gastos = ? "
                    "WHERE centro = ? AND periodo = ?", (ingresos, gastos, centro, periodo)).rowcount
    if not n:
        con.execute("INSERT INTO presupuesto_centro (centro, periodo, ingresos, gastos) "
                    "VALUES (?, ?, ?, ?)", (centro, periodo, ingresos, gastos))
    auditar(con, "presupuesto", "centro_costo", centro,
            f"{periodo} ingresos={ingresos} gastos={gastos}", usuario)
    if commit:
        con.commit()


def fijar_presupuesto_anual(con: sqlite3.Connection, centro: str, anio: int, *,
                            ingresos: float = 0, gastos: float = 0,
                            usuario: str = "sistema") -> None:
    """Reparte un presupuesto anual en 12 meses iguales (el último absorbe el
    redondeo, así la suma da exacto lo anual)."""
    try:
        acum_i = acum_g = 0.0
        for mes in range(1, 13):
            if mes < 12:
                i, g = round(ingresos / 12, 2), round(gastos / 12, 2)
            else:
                i, g = round(ingresos - acum_i, 2), round(gastos - acum_g, 2)
            acum_i += i
            acum_g += g
            fijar_presupuesto(con, centro, f"{anio:04d}-{mes:02d}", ingresos=i, gastos=g,
                              usuario=usuario, commit=False)
        con.commit()
    except Exception:
        con.rollback()
        raise


def presupuesto(con: sqlite3.Connection, anio: int) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT centro, periodo, ingresos, gastos FROM presupuesto_centro "
        "WHERE periodo BETWEEN ? AND ? ORDER BY centro, periodo",
        (f"{anio:04d}-01", f"{anio:04d}-12"))]


def _real_por_centro_y_mes(con, d: str, h: str) -> dict:
    """{(centro, 'AAAA-MM'): {'ingresos', 'gastos'}} de los asientos vigentes."""
    filas = con.execute(
        "SELECT COALESCE(m.centro_costo, 'SIN ASIGNAR') AS centro, "
        "SUBSTR(a.fecha, 1, 7) AS periodo, c.naturaleza, SUM(m.haber - m.debe) AS neto "
        "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
        "JOIN cuenta c ON c.codigo = m.cuenta "
        "WHERE a.anulado = 0 AND a.fecha BETWEEN ? AND ? AND c.naturaleza IN ('INGRESO','GASTO') "
        "GROUP BY COALESCE(m.centro_costo, 'SIN ASIGNAR'), SUBSTR(a.fecha, 1, 7), c.naturaleza",
        (d, h)).fetchall()
    out: dict = {}
    for f in filas:
        x = out.setdefault((f["centro"], f["periodo"]), {"ingresos": 0.0, "gastos": 0.0})
        if f["naturaleza"] == "INGRESO":
            x["ingresos"] += f["neto"]
        else:
            x["gastos"] -= f["neto"]
    return out


def resultado_mensual(con: sqlite3.Connection, anio: int) -> dict:
    """Resultado de cada centro mes a mes (la "sábana" del año)."""
    d, h = f"{anio:04d}-01-01", f"{anio:04d}-12-31"
    real = _real_por_centro_y_mes(con, d, h)
    nombres = {r["codigo"]: r["nombre"] for r in con.execute("SELECT codigo, nombre FROM centro_costo")}
    meses = [f"{anio:04d}-{m:02d}" for m in range(1, 13)]
    filas = []
    for centro in sorted({c for c, _ in real}):
        res = [round(real.get((centro, p), {}).get("ingresos", 0)
                     - real.get((centro, p), {}).get("gastos", 0), 2) for p in meses]
        filas.append({"centro": centro, "nombre": nombres.get(centro, centro),
                      "meses": res, "total": round(sum(res), 2)})
    totales = [round(sum(f["meses"][i] for f in filas), 2) for i in range(12)]
    return {"anio": anio, "meses": meses, "centros": filas,
            "total": {"meses": totales, "total": round(sum(totales), 2)}}


def _desvio(real: float, ppto: float) -> dict:
    dif = round(real - ppto, 2)
    return {"real": round(real, 2), "presupuesto": round(ppto, 2), "desvio": dif,
            "desvio_pct": round(dif / ppto * 100, 1) if ppto else None}


def comparativo(con: sqlite3.Connection, anio: int, hasta_mes: int = 12) -> dict:
    """Real contra presupuesto por centro, acumulado de enero a `hasta_mes`.

    En ingresos un desvío positivo es bueno (se vendió más); en gastos, un
    desvío positivo es malo (se gastó más). `alerta` marca los centros cuyo
    gasto real superó lo presupuestado."""
    if not 1 <= hasta_mes <= 12:
        raise ErrorCentro("El mes debe estar entre 1 y 12")
    import calendar
    d = f"{anio:04d}-01-01"
    h = f"{anio:04d}-{hasta_mes:02d}-{calendar.monthrange(anio, hasta_mes)[1]:02d}"
    real = _real_por_centro_y_mes(con, d, h)
    ppto: dict[str, dict] = {}
    for r in con.execute(
            "SELECT centro, SUM(ingresos) AS i, SUM(gastos) AS g FROM presupuesto_centro "
            "WHERE periodo BETWEEN ? AND ? GROUP BY centro", (d[:7], h[:7])):
        ppto[r["centro"]] = {"ingresos": r["i"] or 0, "gastos": r["g"] or 0}
    tot_real: dict[str, dict] = {}
    for (centro, _p), v in real.items():
        x = tot_real.setdefault(centro, {"ingresos": 0.0, "gastos": 0.0})
        x["ingresos"] += v["ingresos"]
        x["gastos"] += v["gastos"]
    nombres = {r["codigo"]: r["nombre"] for r in con.execute("SELECT codigo, nombre FROM centro_costo")}
    filas = []
    suma = {"ri": 0.0, "rg": 0.0, "pi": 0.0, "pg": 0.0}
    for centro in sorted(set(tot_real) | set(ppto)):
        r = tot_real.get(centro, {"ingresos": 0.0, "gastos": 0.0})
        p = ppto.get(centro, {"ingresos": 0.0, "gastos": 0.0})
        suma["ri"] += r["ingresos"]; suma["rg"] += r["gastos"]
        suma["pi"] += p["ingresos"]; suma["pg"] += p["gastos"]
        filas.append({
            "centro": centro, "nombre": nombres.get(centro, centro),
            "ingresos": _desvio(r["ingresos"], p["ingresos"]),
            "gastos": _desvio(r["gastos"], p["gastos"]),
            "resultado": _desvio(r["ingresos"] - r["gastos"], p["ingresos"] - p["gastos"]),
            "tiene_presupuesto": centro in ppto,
            "alerta": centro in ppto and r["gastos"] > p["gastos"] + 0.005,
        })
    return {"anio": anio, "hasta_mes": hasta_mes, "desde": d, "hasta": h, "centros": filas,
            "total": {"ingresos": _desvio(suma["ri"], suma["pi"]),
                      "gastos": _desvio(suma["rg"], suma["pg"]),
                      "resultado": _desvio(suma["ri"] - suma["rg"], suma["pi"] - suma["pg"])}}
