"""Libro mayor y estados financieros."""
from __future__ import annotations

import sqlite3

from .cuentas import SIGNO_DEBE


def _filtro_fecha(desde: str | None, hasta: str | None, params: list) -> str:
    sql = ""
    if desde:
        sql += " AND a.fecha >= ?"
        params.append(desde)
    if hasta:
        sql += " AND a.fecha <= ?"
        params.append(hasta)
    return sql


def mayor(con: sqlite3.Connection, cuenta: str, desde: str | None = None,
          hasta: str | None = None, incluir_anulados: bool = False) -> dict:
    params: list = [cuenta]
    sql = (
        "SELECT a.id AS asiento_id, a.fecha, a.concepto, m.debe, m.haber, m.detalle "
        "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
        "WHERE m.cuenta = ?"
    )
    if not incluir_anulados:
        sql += " AND a.anulado = 0"
    sql += _filtro_fecha(desde, hasta, params)
    sql += " ORDER BY a.fecha, a.id"

    signo = SIGNO_DEBE[con.execute(
        "SELECT naturaleza FROM cuenta WHERE codigo = ?", (cuenta,)
    ).fetchone()["naturaleza"]]

    saldo = 0.0
    lineas = []
    td = th = 0.0
    for r in con.execute(sql, params):
        saldo += signo * (r["debe"] - r["haber"])
        td += r["debe"]
        th += r["haber"]
        lineas.append({**dict(r), "saldo": round(saldo, 2)})
    return {
        "cuenta": cuenta,
        "movimientos": lineas,
        "total_debe": round(td, 2),
        "total_haber": round(th, 2),
        "saldo": round(saldo, 2),
    }


def balance_comprobacion(con: sqlite3.Connection, desde: str | None = None,
                         hasta: str | None = None) -> dict:
    params: list = []
    sql = (
        "SELECT m.cuenta, c.nombre, c.naturaleza, "
        "SUM(m.debe) AS debe, SUM(m.haber) AS haber "
        "FROM movimiento m "
        "JOIN asiento a ON a.id = m.asiento_id "
        "JOIN cuenta c ON c.codigo = m.cuenta "
        "WHERE a.anulado = 0"
    )
    sql += _filtro_fecha(desde, hasta, params)
    sql += " GROUP BY m.cuenta, c.nombre, c.naturaleza ORDER BY m.cuenta"

    filas = []
    td = th = ts_deudor = ts_acreedor = 0.0
    for r in con.execute(sql, params):
        debe, haber = r["debe"] or 0.0, r["haber"] or 0.0
        neto = round(debe - haber, 2)
        filas.append({
            "cuenta": r["cuenta"], "nombre": r["nombre"],
            "debe": round(debe, 2), "haber": round(haber, 2),
            "saldo_deudor": neto if neto > 0 else 0.0,
            "saldo_acreedor": -neto if neto < 0 else 0.0,
        })
        td += debe
        th += haber
        ts_deudor += neto if neto > 0 else 0.0
        ts_acreedor += -neto if neto < 0 else 0.0
    return {
        "filas": filas,
        "total_debe": round(td, 2), "total_haber": round(th, 2),
        "total_saldo_deudor": round(ts_deudor, 2),
        "total_saldo_acreedor": round(ts_acreedor, 2),
        "cuadra": abs(td - th) < 0.01,
    }


def _saldos_por_naturaleza(con, naturalezas, desde, hasta):
    params: list = list(naturalezas)
    marc = ",".join("?" * len(naturalezas))
    sql = (
        f"SELECT m.cuenta, c.nombre, c.naturaleza, "
        f"SUM(m.debe) - SUM(m.haber) AS neto "
        f"FROM movimiento m "
        f"JOIN asiento a ON a.id = m.asiento_id "
        f"JOIN cuenta c ON c.codigo = m.cuenta "
        f"WHERE a.anulado = 0 AND c.naturaleza IN ({marc})"
    )
    sql += _filtro_fecha(desde, hasta, params)
    sql += (" GROUP BY m.cuenta, c.nombre, c.naturaleza "
            "HAVING ABS(SUM(m.debe) - SUM(m.haber)) > 0.005 ORDER BY m.cuenta")
    return con.execute(sql, params).fetchall()


def _es(prefijos, codigo):
    return any(codigo.startswith(p) for p in prefijos)


def estado_resultados(con: sqlite3.Connection, desde: str | None = None,
                      hasta: str | None = None) -> dict:
    ingresos, gastos = [], []
    total_ing = total_gas = 0.0
    ventas = costo_ventas = gastos_operativos = otros_gastos = otros_ingresos = 0.0
    fin_gastos = fin_ingresos = 0.0
    for r in _saldos_por_naturaleza(con, ("INGRESO", "GASTO"), desde, hasta):
        cod = r["cuenta"]
        if r["naturaleza"] == "INGRESO":
            val = round(-r["neto"], 2)  # ingresos: saldo acreedor
            ingresos.append({"cuenta": cod, "nombre": r["nombre"], "importe": val})
            total_ing += val
            if _es(("70",), cod):
                ventas += val
            elif _es(("7600",), cod):
                fin_ingresos += val
            else:
                otros_ingresos += val
        else:
            val = round(r["neto"], 2)
            gastos.append({"cuenta": cod, "nombre": r["nombre"], "importe": val})
            total_gas += val
            if _es(("60", "61"), cod):
                costo_ventas += val
            elif _es(("62", "64", "68"), cod):
                gastos_operativos += val
            elif _es(("66",), cod):
                fin_gastos += val
            else:
                otros_gastos += val

    utilidad_bruta = round(ventas - costo_ventas, 2)
    resultado_operativo = round(utilidad_bruta - gastos_operativos, 2)
    resultado = round(total_ing - total_gas, 2)
    return {
        "desde": desde, "hasta": hasta,
        "ingresos": ingresos, "gastos": gastos,
        "total_ingresos": round(total_ing, 2),
        "total_gastos": round(total_gas, 2),
        "resultado": resultado,
        # subtotales al estilo de un estado de resultados clasificado
        "resumen": {
            "ventas": round(ventas, 2),
            "costo_ventas": round(costo_ventas, 2),
            "utilidad_bruta": utilidad_bruta,
            "gastos_operativos": round(gastos_operativos, 2),
            "resultado_operativo": resultado_operativo,
            "resultados_financieros": round(fin_ingresos - fin_gastos, 2),
            "otros_ingresos": round(otros_ingresos, 2),
            "otros_gastos": round(otros_gastos, 2),
            "resultado_ejercicio": resultado,
        },
    }


def _clasif_activo(codigo):
    return "no_corriente" if _es(("2",), codigo) else "corriente"


def balance_general(con: sqlite3.Connection, hasta: str | None = None) -> dict:
    activo, pasivo, patrimonio = [], [], []
    ta = tp = tpat = 0.0
    ac_corr = ac_nocorr = 0.0
    for r in _saldos_por_naturaleza(con, ("ACTIVO", "PASIVO", "PATRIMONIO"), None, hasta):
        cod = r["cuenta"]
        if r["naturaleza"] == "ACTIVO":
            val = round(r["neto"], 2)
            clas = _clasif_activo(cod)
            activo.append({"cuenta": cod, "nombre": r["nombre"], "importe": val,
                           "clasificacion": clas})
            ta += val
            if clas == "corriente":
                ac_corr += val
            else:
                ac_nocorr += val
        elif r["naturaleza"] == "PASIVO":
            val = round(-r["neto"], 2)
            pasivo.append({"cuenta": cod, "nombre": r["nombre"], "importe": val,
                           "clasificacion": "corriente"})
            tp += val
        else:
            val = round(-r["neto"], 2)
            patrimonio.append({"cuenta": cod, "nombre": r["nombre"], "importe": val})
            tpat += val
    resultado = estado_resultados(con, None, hasta)["resultado"]
    return {
        "hasta": hasta,
        "activo": activo, "pasivo": pasivo, "patrimonio": patrimonio,
        "total_activo": round(ta, 2),
        "activo_corriente": round(ac_corr, 2),
        "activo_no_corriente": round(ac_nocorr, 2),
        "total_pasivo": round(tp, 2),
        "total_patrimonio": round(tpat, 2),
        "resultado_ejercicio": resultado,
        "total_pasivo_patrimonio": round(tp + tpat + resultado, 2),
        "cuadra": abs(ta - (tp + tpat + resultado)) < 0.01,
    }


def libro_mayor(con: sqlite3.Connection, desde: str | None = None,
                hasta: str | None = None, incluir_sin_movimiento: bool = False) -> dict:
    """Libro mayor de todas las cuentas imputables, con saldo anterior, del período y final."""
    cuentas = con.execute(
        "SELECT codigo, nombre, naturaleza FROM cuenta WHERE imputable = 1 ORDER BY codigo"
    ).fetchall()
    salida = []
    for c in cuentas:
        signo = SIGNO_DEBE[c["naturaleza"]]
        ant = 0.0
        if desde:
            r = con.execute(
                "SELECT COALESCE(SUM(m.debe - m.haber), 0) AS n FROM movimiento m "
                "JOIN asiento a ON a.id = m.asiento_id "
                "WHERE m.cuenta = ? AND a.anulado = 0 AND a.fecha < ?", (c["codigo"], desde),
            ).fetchone()
            ant = round(signo * r["n"], 2)
        params: list = [c["codigo"]]
        sql = ("SELECT a.id AS asiento_id, a.fecha, a.concepto, m.debe, m.haber "
               "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
               "WHERE m.cuenta = ? AND a.anulado = 0")
        sql += _filtro_fecha(desde, hasta, params)
        sql += " ORDER BY a.fecha, a.id"
        movs = []
        saldo = ant
        td = th = 0.0
        for m in con.execute(sql, params):
            saldo += signo * (m["debe"] - m["haber"])
            td += m["debe"]
            th += m["haber"]
            movs.append({**dict(m), "saldo": round(saldo, 2)})
        if not movs and not incluir_sin_movimiento:
            continue
        salida.append({
            "cuenta": c["codigo"], "nombre": c["nombre"], "naturaleza": c["naturaleza"],
            "saldo_anterior": ant, "debe": round(td, 2), "haber": round(th, 2),
            "saldo_final": round(saldo, 2), "movimientos": movs,
        })
    return {"desde": desde, "hasta": hasta, "cuentas": salida}
