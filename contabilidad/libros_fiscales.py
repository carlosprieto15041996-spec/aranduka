"""Libros fiscales de Paraguay: libro IVA (compras y ventas) desde las facturas
registradas, resumen para el formulario 120, libro diario formal y flujo de caja.
"""
from __future__ import annotations

import sqlite3
from datetime import date

CUENTAS_TESORERIA_PREFIJO = "57"


def _rango(desde, hasta):
    return desde or "0000-01-01", hasta or date.today().isoformat()


_SQL_LIBRO_IVA = (
    # facturas (signo +) y notas (NC -1, ND +1)
    "SELECT f.fecha, f.numero AS comprobante, 'FAC' AS doc, f.timbrado, "
    "f.gravado_10, f.iva_10, f.gravado_5, f.iva_5, f.exento, f.exportacion, f.total, "
    "t.nombre AS tercero, t.nif "
    "FROM factura f JOIN tercero t ON t.id = f.tercero_id "
    "WHERE f.tipo = ? AND f.estado = 'REGISTRADA' AND f.fecha BETWEEN ? AND ? "
    "UNION ALL "
    "SELECT n.fecha, n.numero, n.clase, n.timbrado, "
    "n.gravado_10 * s.m, n.iva_10 * s.m, n.gravado_5 * s.m, n.iva_5 * s.m, "
    "n.exento * s.m, n.exportacion * s.m, n.total * s.m, t.nombre, t.nif "
    "FROM nota n JOIN tercero t ON t.id = n.tercero_id "
    "JOIN (SELECT 'NC' AS c, -1 AS m UNION SELECT 'ND', 1) s ON s.c = n.clase "
    "WHERE n.tipo = ? AND n.estado = 'REGISTRADA' AND n.fecha BETWEEN ? AND ? "
    "ORDER BY 1, 2"
)


def _libro_iva(con, tipo, desde, hasta):
    d, h = _rango(desde, hasta)
    filas = []
    T = {"gravado_10": 0.0, "iva_10": 0.0, "gravado_5": 0.0, "iva_5": 0.0,
         "exento": 0.0, "exportacion": 0.0, "gravado": 0.0, "iva": 0.0, "total": 0.0}
    for f in con.execute(_SQL_LIBRO_IVA, (tipo, d, h, tipo, d, h)):
        grav = round(f["gravado_10"] + f["gravado_5"], 2)
        iva = round(f["iva_10"] + f["iva_5"], 2)
        filas.append({
            "fecha": f["fecha"], "comprobante": f["comprobante"], "doc": f["doc"],
            "timbrado": f["timbrado"], "tercero": f["tercero"], "ruc": f["nif"],
            "gravado_10": round(f["gravado_10"], 2), "iva_10": round(f["iva_10"], 2),
            "gravado_5": round(f["gravado_5"], 2), "iva_5": round(f["iva_5"], 2),
            "exento": round(f["exento"], 2), "exportacion": round(f["exportacion"], 2),
            "gravado": grav, "iva": iva, "total": round(f["total"], 2),
        })
        for k in ("gravado_10", "iva_10", "gravado_5", "iva_5", "exento", "exportacion"):
            T[k] += f[k]
        T["gravado"] += grav
        T["iva"] += iva
        T["total"] += f["total"]
    T = {k: round(v, 2) for k, v in T.items()}
    return {"desde": d, "hasta": h, "filas": filas,
            "total_gravado": T["gravado"], "total_iva": T["iva"], "total": T["total"],
            "totales": T}


def libro_iva_ventas(con: sqlite3.Connection, desde: str | None = None,
                     hasta: str | None = None) -> dict:
    return _libro_iva(con, "VENTA", desde, hasta)


def libro_iva_compras(con: sqlite3.Connection, desde: str | None = None,
                      hasta: str | None = None) -> dict:
    return _libro_iva(con, "COMPRA", desde, hasta)


def resumen_iva(con: sqlite3.Connection, desde: str | None = None,
                hasta: str | None = None) -> dict:
    """Datos base del formulario 120 (IVA general), con desglose por tasa."""
    ventas = libro_iva_ventas(con, desde, hasta)
    compras = libro_iva_compras(con, desde, hasta)
    v, c = ventas["totales"], compras["totales"]
    debito = v["iva"]
    credito = c["iva"]

    # Prorrateo del crédito fiscal: si hay ventas exentas, solo es deducible la
    # proporción del crédito que corresponde a las ventas gravadas. La
    # exportación (tasa 0%) NO es "exenta": a diferencia de ella, preserva el
    # derecho a crédito fiscal — por eso integra el numerador, no el denominador
    # de "lo que resta crédito".
    ventas_grav = round(v["gravado_10"] + v["gravado_5"] + v.get("exportacion", 0.0), 2)
    ventas_op = round(ventas_grav + v["exento"], 2)
    prorrateo = None
    credito_deducible = credito
    if v["exento"] > 0 and ventas_op > 0:
        factor = round(ventas_grav / ventas_op, 4)
        credito_deducible = round(credito * factor, 2)
        prorrateo = {
            "factor": factor,
            "ventas_gravadas": ventas_grav,
            "ventas_exentas": round(v["exento"], 2),
            "credito_total": credito,
            "credito_deducible": credito_deducible,
            "credito_no_deducible": round(credito - credito_deducible, 2),
        }

    saldo = round(debito - credito_deducible, 2)
    return {
        "desde": ventas["desde"], "hasta": ventas["hasta"],
        "ventas": {"gravado_10": v["gravado_10"], "iva_10": v["iva_10"],
                   "gravado_5": v["gravado_5"], "iva_5": v["iva_5"],
                   "exento": v["exento"], "exportacion": v.get("exportacion", 0.0), "total": v["total"]},
        "compras": {"gravado_10": c["gravado_10"], "iva_10": c["iva_10"],
                    "gravado_5": c["gravado_5"], "iva_5": c["iva_5"],
                    "exento": c["exento"], "exportacion": c.get("exportacion", 0.0), "total": c["total"]},
        "ventas_gravadas": ventas_grav, "debito_fiscal": debito,
        "compras_gravadas": round(c["gravado_10"] + c["gravado_5"], 2),
        "credito_fiscal": credito, "credito_fiscal_deducible": credito_deducible,
        "prorrateo": prorrateo,
        "saldo": abs(saldo),
        "resultado": "A PAGAR" if saldo > 0 else ("A FAVOR" if saldo < 0 else "SIN MOVIMIENTO"),
    }


def libro_diario(con: sqlite3.Connection, desde: str | None = None,
                 hasta: str | None = None) -> dict:
    d, h = _rango(desde, hasta)
    asientos_ = con.execute(
        "SELECT id, fecha, concepto, referencia, anulado FROM asiento "
        "WHERE fecha BETWEEN ? AND ? ORDER BY fecha, id", (d, h),
    ).fetchall()
    filas = []
    tot_debe = tot_haber = 0.0
    for a in asientos_:
        movs = con.execute(
            "SELECT m.cuenta, c.nombre, m.debe, m.haber, m.detalle "
            "FROM movimiento m JOIN cuenta c ON c.codigo = m.cuenta "
            "WHERE m.asiento_id = ? ORDER BY m.id", (a["id"],),
        ).fetchall()
        filas.append({**dict(a), "movimientos": [dict(m) for m in movs]})
        if not a["anulado"]:
            tot_debe += sum(m["debe"] for m in movs)
            tot_haber += sum(m["haber"] for m in movs)
    return {"desde": d, "hasta": h, "asientos": filas,
            "total_debe": round(tot_debe, 2), "total_haber": round(tot_haber, 2)}


# --------------------------------------------------------------- flujo de caja
_CATEGORIAS = [
    ("Cobros de clientes", ("43",)),
    ("Pagos a proveedores", ("40",)),
    ("Pagos de compras y gastos", ("6", "3")),
    ("Sueldos y cargas sociales", ("64", "465", "476", "475")),
    ("Impuestos (IVA, retenciones)", ("47",)),
    ("Inversiones en bienes de uso", ("2",)),
    ("Financiación (préstamos, capital)", ("52", "10", "12")),
]


def _categoria(cuenta: str) -> str:
    for etiqueta, prefijos in _CATEGORIAS:
        if any(cuenta.startswith(p) for p in prefijos):
            return etiqueta
    return "Otros movimientos"


def flujo_caja(con: sqlite3.Connection, desde: str | None = None,
               hasta: str | None = None) -> dict:
    d, h = _rango(desde, hasta)

    def _saldo_tesoreria(tope_exclusivo=None, tope_inclusivo=None):
        sql = ("SELECT COALESCE(SUM(m.debe - m.haber), 0) AS s FROM movimiento m "
               "JOIN asiento a ON a.id = m.asiento_id "
               "WHERE a.anulado = 0 AND m.cuenta LIKE '57%'")
        params: list = []
        if tope_exclusivo:
            sql += " AND a.fecha < ?"; params.append(tope_exclusivo)
        if tope_inclusivo:
            sql += " AND a.fecha <= ?"; params.append(tope_inclusivo)
        return round(con.execute(sql, params).fetchone()["s"], 2)

    saldo_inicial = _saldo_tesoreria(tope_exclusivo=d)
    saldo_final = _saldo_tesoreria(tope_inclusivo=h)

    # por cada asiento que toca tesorería, repartir el movimiento neto de caja
    # entre las contrapartidas según su categoría
    asientos_caja = con.execute(
        "SELECT a.id, SUM(CASE WHEN m.cuenta LIKE '57%' THEN m.debe - m.haber ELSE 0 END) AS caja "
        "FROM asiento a JOIN movimiento m ON m.asiento_id = a.id "
        "WHERE a.anulado = 0 AND a.fecha BETWEEN ? AND ? "
        "GROUP BY a.id "
        "HAVING ABS(SUM(CASE WHEN m.cuenta LIKE '57%' THEN m.debe - m.haber ELSE 0 END)) > 0.005",
        (d, h),
    ).fetchall()

    cats: dict[str, float] = {}
    for a in asientos_caja:
        contras = con.execute(
            "SELECT m.cuenta, m.debe - m.haber AS neto FROM movimiento m "
            "WHERE m.asiento_id = ? AND m.cuenta NOT LIKE '57%'", (a["id"],),
        ).fetchall()
        base = sum(abs(c["neto"]) for c in contras) or 1.0
        for c in contras:
            parte = a["caja"] * (abs(c["neto"]) / base)
            cats[_categoria(c["cuenta"])] = round(cats.get(_categoria(c["cuenta"]), 0.0) + parte, 2)

    entradas = {k: v for k, v in cats.items() if v > 0}
    salidas = {k: -v for k, v in cats.items() if v < 0}
    flujo_neto = round(sum(cats.values()), 2)
    return {
        "desde": d, "hasta": h,
        "saldo_inicial": saldo_inicial,
        "entradas": entradas, "salidas": salidas,
        "flujo_neto": flujo_neto,
        "saldo_final": saldo_final,
        "cuadra": abs(round(saldo_inicial + flujo_neto - saldo_final, 2)) < 0.01,
    }
