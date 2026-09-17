"""Indicadores agregados para el cuadro de mando."""
from __future__ import annotations

import sqlite3
from datetime import date

from . import cartera, config, inventario, nomina, reportes


def _redondear(con, x):
    return config.redondear(con, x or 0.0)


def resumen(con: sqlite3.Connection, hasta: str | None = None) -> dict:
    tope = hasta or date.today().isoformat()

    tesoreria = con.execute(
        "SELECT COALESCE(SUM(m.debe - m.haber), 0) AS s FROM movimiento m "
        "JOIN asiento a ON a.id = m.asiento_id "
        "WHERE a.anulado = 0 AND a.fecha <= ? AND m.cuenta LIKE '57%'",
        (tope,),
    ).fetchone()["s"]
    tesoreria_detalle = [
        {"cuenta": r["codigo"], "nombre": r["nombre"], "saldo": _redondear(con, r["s"])}
        for r in con.execute(
            "SELECT c.codigo, c.nombre, COALESCE(SUM(m.debe - m.haber), 0) AS s "
            "FROM cuenta c LEFT JOIN ("
            "  SELECT m.cuenta AS cuenta, m.debe AS debe, m.haber AS haber FROM movimiento m "
            "  JOIN asiento a ON a.id = m.asiento_id AND a.anulado = 0 AND a.fecha <= ?"
            ") m ON m.cuenta = c.codigo "
            "WHERE c.codigo LIKE '57%' AND c.imputable = 1 "
            "GROUP BY c.codigo, c.nombre ORDER BY c.codigo", (tope,),
        )
    ]

    er = reportes.estado_resultados(con, None, tope)

    def _cartera(sentido):
        filas = cartera.pendientes(con, sentido, tope)
        return {
            "total": _redondear(con, sum(f["pendiente"] for f in filas)),
            "vencido": _redondear(con, sum(f["pendiente"] for f in filas if f["dias_vencido"] > 0)),
            "documentos": len(filas),
        }

    ventas_mes = [
        {"mes": r["mes"], "importe": _redondear(con, r["s"])}
        for r in con.execute(
            "SELECT substr(a.fecha, 1, 7) AS mes, SUM(m.haber - m.debe) AS s "
            "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
            "JOIN cuenta c ON c.codigo = m.cuenta "
            "WHERE c.naturaleza = 'INGRESO' AND a.anulado = 0 AND a.fecha <= ? "
            "GROUP BY mes ORDER BY mes", (tope,),
        )
    ]
    gastos_cuenta = [
        {"cuenta": r["codigo"], "nombre": r["nombre"], "importe": _redondear(con, r["s"])}
        for r in con.execute(
            "SELECT c.codigo, c.nombre, SUM(m.debe - m.haber) AS s "
            "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
            "JOIN cuenta c ON c.codigo = m.cuenta "
            "WHERE c.naturaleza = 'GASTO' AND a.anulado = 0 AND a.fecha <= ? "
            "GROUP BY c.codigo, c.nombre HAVING SUM(m.debe - m.haber) > 0 "
            "ORDER BY s DESC LIMIT 8", (tope,),
        )
    ]

    inv = inventario.valoracion(con, a_fecha=tope)
    bajo_min = inventario.bajo_minimo(con)

    ult = con.execute(
        "SELECT periodo FROM nomina WHERE tipo = 'MENSUAL' AND estado != 'ANULADA' "
        "ORDER BY periodo DESC LIMIT 1"
    ).fetchone()
    nom = None
    if ult:
        ls = nomina.libro_sueldos(con, ult["periodo"])
        pi = nomina.planilla_ips(con, ult["periodo"])
        nom = {"periodo": ult["periodo"], "empleados": len(ls["empleados"]),
               "liquido": _redondear(con, ls["totales"]["liquido"]),
               "ips_a_ingresar": _redondear(con, pi["total_a_ingresar"])}

    return {
        "fecha": tope,
        "moneda": config.get(con, "moneda", "PYG"),
        "tesoreria": _redondear(con, tesoreria),
        "tesoreria_detalle": tesoreria_detalle,
        "resultado": _redondear(con, er["resultado"]),
        "ingresos": _redondear(con, er["total_ingresos"]),
        "gastos": _redondear(con, er["total_gastos"]),
        "por_cobrar": _cartera("COBRAR"),
        "por_pagar": _cartera("PAGAR"),
        "inventario_valor": _redondear(con, inv["total"]),
        "inventario_productos": len(inv["productos"]),
        "inventario_bajo_minimo": len(bajo_min),
        "nomina": nom,
        "ventas_mensuales": ventas_mes,
        "gastos_por_cuenta": gastos_cuenta,
    }
