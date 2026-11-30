"""Indicadores agregados para el cuadro de mando."""
from __future__ import annotations

import sqlite3
from datetime import date

from . import cartera, config, inventario, nomina, reportes


def _redondear(con, x):
    return config.redondear(con, x or 0.0)


def _variacion_pct(actual, anterior):
    if not anterior:
        return None
    return round((actual - anterior) / abs(anterior) * 100, 1)


def _tope_hace_un_anio(tope: str) -> str:
    d = date.fromisoformat(tope)
    try:
        return d.replace(year=d.year - 1).isoformat()
    except ValueError:      # 29 de febrero en un año no bisiesto
        return d.replace(year=d.year - 1, day=28).isoformat()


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

    bal = reportes.balance_general(con, tope)
    ac, pc = bal["activo_corriente"], bal["pasivo_corriente"]
    ratios = {
        "liquidez_corriente": round(ac / pc, 2) if pc else None,
        "prueba_acida": round((ac - inv["total"]) / pc, 2) if pc else None,
        "endeudamiento": round(bal["total_pasivo"] / bal["total_activo"], 2) if bal["total_activo"] else None,
        "rentabilidad_patrimonio": (round(er["resultado"] / bal["total_patrimonio"], 4)
                                    if bal["total_patrimonio"] else None),
        "margen_neto": round(er["resultado"] / er["total_ingresos"], 4) if er["total_ingresos"] else None,
    }

    anio_actual = int(tope[:4])
    tope_anterior = _tope_hace_un_anio(tope)
    er_actual = reportes.estado_resultados(con, f"{anio_actual}-01-01", tope,
                                          sin_regularizacion=True)
    er_anterior = reportes.estado_resultados(con, f"{anio_actual - 1}-01-01", tope_anterior,
                                            sin_regularizacion=True)
    comparacion_anual = {
        "hasta_anterior": tope_anterior,
        "resultado_actual": _redondear(con, er_actual["resultado"]),
        "resultado_anterior": _redondear(con, er_anterior["resultado"]),
        "variacion_resultado_pct": _variacion_pct(er_actual["resultado"], er_anterior["resultado"]),
        "ventas_actual": _redondear(con, er_actual["total_ingresos"]),
        "ventas_anterior": _redondear(con, er_anterior["total_ingresos"]),
        "variacion_ventas_pct": _variacion_pct(er_actual["total_ingresos"], er_anterior["total_ingresos"]),
    }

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
        "ratios": ratios,
        "comparacion_anual": comparacion_anual,
    }
