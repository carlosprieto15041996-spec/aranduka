"""Libro mayor y estados financieros."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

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
        "grupos": _arbol_cuentas(
            con, [{"cuenta": f["cuenta"], "importe": round(f["saldo_deudor"] - f["saldo_acreedor"], 2)}
                 for f in filas]),
        "total_debe": round(td, 2), "total_haber": round(th, 2),
        "total_saldo_deudor": round(ts_deudor, 2),
        "total_saldo_acreedor": round(ts_acreedor, 2),
        "cuadra": abs(td - th) < 0.01,
    }


# Asiento de regularización del cierre (cierre.regularizar): salda ingresos y
# gastos contra el resultado del ejercicio. Las liquidaciones de impuestos y el
# estado de resultados del año lo excluyen; si no, un año ya regularizado da 0.
REF_REGULARIZACION = "REGULARIZACION-%"


def _saldos_por_naturaleza(con, naturalezas, desde, hasta, sin_regularizacion=False):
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
    if sin_regularizacion:
        sql += " AND (a.referencia IS NULL OR a.referencia NOT LIKE ?)"
        params.append(REF_REGULARIZACION)
    sql += _filtro_fecha(desde, hasta, params)
    sql += (" GROUP BY m.cuenta, c.nombre, c.naturaleza "
            "HAVING ABS(SUM(m.debe) - SUM(m.haber)) > 0.005 ORDER BY m.cuenta")
    return con.execute(sql, params).fetchall()


def _es(prefijos, codigo):
    return any(codigo.startswith(p) for p in prefijos)


def estado_resultados(con: sqlite3.Connection, desde: str | None = None,
                      hasta: str | None = None, *, sin_regularizacion: bool = False) -> dict:
    """Ingresos y gastos del período.

    `sin_regularizacion=True` muestra la actividad del año aunque ya se haya
    regularizado (lo que quieren ver el reporte y las liquidaciones de IRE/IRP).
    El balance general lo llama sin eso: después de regularizar, el resultado ya
    está en la cuenta de resultado del ejercicio y no hay que sumarlo dos veces."""
    ingresos, gastos = [], []
    total_ing = total_gas = 0.0
    ventas = costo_ventas = gastos_operativos = otros_gastos = otros_ingresos = 0.0
    fin_gastos = fin_ingresos = 0.0
    for r in _saldos_por_naturaleza(con, ("INGRESO", "GASTO"), desde, hasta, sin_regularizacion):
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


def _clasif_pasivo(codigo):
    return "no_corriente" if _es(("55",), codigo) else "corriente"


def _arbol_cuentas(con: sqlite3.Connection, filas: list[dict]) -> list[dict]:
    """Agrupa un listado plano de {cuenta, importe, ...} bajo sus cuentas padre
    (cuenta.codigo_padre), con subtotal por grupo. Sirve para presentar el
    balance como una lista jerárquica (p. ej. '43 Créditos' sumando sus hijas
    4300/4310/4390) en vez de una lista plana de cuentas hoja."""
    cuentas = {r["codigo"]: dict(r) for r in con.execute(
        "SELECT codigo, nombre, codigo_padre FROM cuenta")}
    saldos = {f["cuenta"]: f for f in filas}
    subtotales: dict[str, float] = {}

    for f in filas:
        padre = cuentas.get(f["cuenta"], {}).get("codigo_padre")
        while padre:
            subtotales[padre] = subtotales.get(padre, 0.0) + f["importe"]
            padre = cuentas.get(padre, {}).get("codigo_padre")

    hijos_de: dict[str | None, list[str]] = {}
    for cod, c in cuentas.items():
        hijos_de.setdefault(c["codigo_padre"], []).append(cod)

    def _nodo(codigo):
        hijos_cod = sorted(hijos_de.get(codigo, []))
        if hijos_cod:
            hijos = [n for n in (_nodo(h) for h in hijos_cod) if n is not None]
            if not hijos:
                return None
            return {"cuenta": codigo, "nombre": cuentas[codigo]["nombre"],
                    "importe": round(subtotales.get(codigo, 0.0), 2),
                    "es_grupo": True, "hijos": hijos}
        if codigo not in saldos:
            return None
        f = saldos[codigo]
        nodo = {"cuenta": codigo, "nombre": cuentas[codigo]["nombre"],
                "importe": f["importe"], "es_grupo": False}
        if "clasificacion" in f:
            nodo["clasificacion"] = f["clasificacion"]
        return nodo

    raices = sorted(hijos_de.get(None, []))
    return [n for n in (_nodo(cod) for cod in raices) if n is not None]


def balance_general(con: sqlite3.Connection, hasta: str | None = None) -> dict:
    activo, pasivo, patrimonio = [], [], []
    ta = tp = tpat = 0.0
    ac_corr = ac_nocorr = 0.0
    pc_corr = pc_nocorr = 0.0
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
            clas = _clasif_pasivo(cod)
            pasivo.append({"cuenta": cod, "nombre": r["nombre"], "importe": val,
                           "clasificacion": clas})
            tp += val
            if clas == "corriente":
                pc_corr += val
            else:
                pc_nocorr += val
        else:
            val = round(-r["neto"], 2)
            patrimonio.append({"cuenta": cod, "nombre": r["nombre"], "importe": val})
            tpat += val
    resultado = estado_resultados(con, None, hasta)["resultado"]
    return {
        "hasta": hasta,
        "activo": activo, "pasivo": pasivo, "patrimonio": patrimonio,
        "grupos": {
            "activo": _arbol_cuentas(con, activo),
            "pasivo": _arbol_cuentas(con, pasivo),
            "patrimonio": _arbol_cuentas(con, patrimonio),
        },
        "total_activo": round(ta, 2),
        "activo_corriente": round(ac_corr, 2),
        "activo_no_corriente": round(ac_nocorr, 2),
        "total_pasivo": round(tp, 2),
        "pasivo_corriente": round(pc_corr, 2),
        "pasivo_no_corriente": round(pc_nocorr, 2),
        "total_patrimonio": round(tpat, 2),
        "resultado_ejercicio": resultado,
        "total_pasivo_patrimonio": round(tp + tpat + resultado, 2),
        "cuadra": abs(ta - (tp + tpat + resultado)) < 0.01,
    }


def _saldo_neto(con: sqlite3.Connection, prefijos: tuple[str, ...], hasta: str | None) -> float:
    """Suma cruda (debe-haber, sin ajustar por naturaleza) desde el origen hasta
    `hasta` de las cuentas cuyo código empieza con alguno de los prefijos."""
    if hasta is None:
        return 0.0
    params: list = [hasta] + [f"{p}%" for p in prefijos]
    sql = ("SELECT COALESCE(SUM(m.debe - m.haber), 0) AS n FROM movimiento m "
           "JOIN asiento a ON a.id = m.asiento_id "
           "WHERE a.anulado = 0 AND a.fecha <= ? AND (" +
           " OR ".join("m.cuenta LIKE ?" for _ in prefijos) + ")")
    return con.execute(sql, params).fetchone()["n"] or 0.0


# cuentas de capital de trabajo operativo (activo/pasivo corriente ligado a la
# operación, no a caja ni a deuda financiera): créditos, existencias, IVA e
# impuestos por cobrar/pagar, proveedores/acreedores, remuneraciones e IPS.
# Se listan códigos explícitos (no un prefijo "47" a secas) porque ese rango
# lo usan cuentas de ACTIVO (4700/4770/4771/4774) Y de PASIVO (4750-4754) a
# la vez en el plan base -- un prefijo ambiguo las mezclaría.
_ACTIVO_OPERATIVO = ("3", "43", "4700", "4770", "4771", "4774")
_PASIVO_OPERATIVO = ("40", "41", "4650", "4750", "4751", "4752", "4753", "4754", "4760")


def flujo_efectivo(con: sqlite3.Connection, desde: str, hasta: str) -> dict:
    """Estado de flujo de efectivo por el método indirecto.

    Operativo   = resultado neto + depreciación del período (partida no
                  monetaria) +/- variación del capital de trabajo operativo.
    Inversión   = compras de activo fijo del período, a costo (ver limitación).
    Financiación = variación de deudas financieras (52/55) + variación del
                  capital aportado (10).

    El total debe reconciliar con la variación real de caja/bancos (57xx)
    entre el día anterior a `desde` y `hasta` -- se expone en 'cuadra'.

    Limitación conocida: las ventas/bajas de activo fijo no se netean contra
    las compras (no se persiste el valor de venta por activo), así que una
    baja con venta en el período puede introducir un pequeño descuadre; y las
    altas de activo fijo cargadas sin asiento (p. ej. por migración) se
    cuentan igual como si hubieran consumido caja este período.
    """
    apertura = (date.fromisoformat(desde) - timedelta(days=1)).isoformat()

    resultado_neto = estado_resultados(con, desde, hasta, sin_regularizacion=True)["resultado"]
    dep = con.execute(
        "SELECT COALESCE(SUM(importe), 0) AS s FROM depreciacion WHERE periodo BETWEEN ? AND ?",
        (desde[:7], hasta[:7]),
    ).fetchone()["s"] or 0.0

    var_activo_op = (_saldo_neto(con, _ACTIVO_OPERATIVO, hasta)
                     - _saldo_neto(con, _ACTIVO_OPERATIVO, apertura))
    var_pasivo_op = (_saldo_neto(con, _PASIVO_OPERATIVO, hasta)
                     - _saldo_neto(con, _PASIVO_OPERATIVO, apertura))
    variacion_capital_trabajo = round(-var_activo_op - var_pasivo_op, 2)
    flujo_operativo = round(resultado_neto + dep + variacion_capital_trabajo, 2)

    compras_activo_fijo = con.execute(
        "SELECT COALESCE(SUM(valor_alta), 0) AS s FROM activo_fijo WHERE fecha_alta BETWEEN ? AND ?",
        (desde, hasta),
    ).fetchone()["s"] or 0.0
    flujo_inversion = round(-compras_activo_fijo, 2)

    var_deuda_fin = (_saldo_neto(con, ("52", "55"), hasta) - _saldo_neto(con, ("52", "55"), apertura))
    var_capital = (_saldo_neto(con, ("10",), hasta) - _saldo_neto(con, ("10",), apertura))
    flujo_financiacion = round(-var_deuda_fin - var_capital, 2)

    flujo_total = round(flujo_operativo + flujo_inversion + flujo_financiacion, 2)
    var_caja = round(_saldo_neto(con, ("57",), hasta) - _saldo_neto(con, ("57",), apertura), 2)

    return {
        "desde": desde, "hasta": hasta,
        "operativo": {
            "resultado_neto": round(resultado_neto, 2),
            "depreciacion": round(dep, 2),
            "variacion_capital_trabajo": variacion_capital_trabajo,
            "total": flujo_operativo,
        },
        "inversion": {"compras_activo_fijo": round(compras_activo_fijo, 2), "total": flujo_inversion},
        "financiacion": {
            "variacion_deuda_financiera": round(-var_deuda_fin, 2),
            "variacion_capital": round(-var_capital, 2),
            "total": flujo_financiacion,
        },
        "flujo_neto_periodo": flujo_total,
        "variacion_caja_real": var_caja,
        "cuadra": abs(flujo_total - var_caja) < 1.0,
    }


def estado_patrimonio(con: sqlite3.Connection, desde: str, hasta: str) -> dict:
    """Estado de cambios en el patrimonio neto: saldo inicial, movimiento del
    período y saldo final de cada componente (capital, resultados acumulados,
    resultado del ejercicio en curso)."""
    apertura = (date.fromisoformat(desde) - timedelta(days=1)).isoformat()
    componentes = []
    total_ini = total_fin = 0.0
    for prefijo, nombre in (("10", "Capital"), ("1200", "Resultados acumulados"),
                            ("1290", "Resultado del ejercicio")):
        ini = round(-_saldo_neto(con, (prefijo,), apertura), 2)
        fin = round(-_saldo_neto(con, (prefijo,), hasta), 2)
        componentes.append({"componente": nombre, "saldo_inicial": ini,
                            "movimiento_periodo": round(fin - ini, 2), "saldo_final": fin})
        total_ini += ini
        total_fin += fin
    return {
        "desde": desde, "hasta": hasta,
        "componentes": componentes,
        "total_inicial": round(total_ini, 2),
        "total_final": round(total_fin, 2),
        "resultado_periodo": estado_resultados(con, desde, hasta, sin_regularizacion=True)["resultado"],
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
