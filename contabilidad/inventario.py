"""Inventario y costeo (coste medio ponderado y FIFO), integrado con la contabilidad.

Sistema de inventario **permanente**: cada entrada/salida actualiza el valor de
existencias y genera su asiento.

    Entrada (compra)          Salida (consumo / venta)      Ajuste (merma / sobrante)
      (D) 3000 Existencias      (D) 6100 Coste de ventas       signo según diferencia
      (H) 4000 / 5720           (H) 3000 Existencias           entre 3000 y 6100

- **PROMEDIO**: coste medio ponderado móvil (`stock_valor / stock_cantidad`).
- **FIFO**: consume las capas (`lote`) más antiguas; el coste de la salida es la
  media ponderada de lo consumido.

El estado actual se mantiene en `producto.stock_cantidad` / `stock_valor`; la
valoración a una fecha pasada se recalcula reproduciendo los movimientos.
"""
from __future__ import annotations

import sqlite3
from datetime import date

from . import asientos
from .asientos import Linea
from .db import auditar

METODOS = {"PROMEDIO", "FIFO"}
EPS = 1e-6


class ErrorInventario(Exception):
    pass


# ------------------------------------------------------------------ productos
def crear_producto(con: sqlite3.Connection, sku: str, nombre: str,
                   metodo: str = "PROMEDIO", *, cuenta_existencias: str = "3000",
                   cuenta_coste: str = "6100", cuenta_ventas: str = "7000",
                   stock_minimo: float = 0, usuario: str = "sistema") -> int:
    metodo = metodo.upper()
    if metodo not in METODOS:
        raise ErrorInventario(f"Método inválido: {metodo}")
    for c in (cuenta_existencias, cuenta_coste, cuenta_ventas):
        if con.execute("SELECT 1 FROM cuenta WHERE codigo = ?", (c,)).fetchone() is None:
            raise ErrorInventario(f"La cuenta {c} no existe")
    try:
        cur = con.execute(
            "INSERT INTO producto (sku, nombre, metodo, cuenta_existencias, cuenta_coste, "
            "cuenta_ventas, stock_minimo) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sku, nombre, metodo, cuenta_existencias, cuenta_coste, cuenta_ventas, stock_minimo),
        )
    except sqlite3.IntegrityError as e:
        raise ErrorInventario(f"SKU duplicado o inválido: {e}") from e
    auditar(con, "crear", "producto", cur.lastrowid, f"{sku} {metodo}", usuario)
    con.commit()
    return cur.lastrowid


def obtener(con: sqlite3.Connection, producto_id: int) -> sqlite3.Row:
    p = con.execute("SELECT * FROM producto WHERE id = ?", (producto_id,)).fetchone()
    if p is None:
        raise ErrorInventario(f"Producto {producto_id} no existe")
    return p


def coste_medio(con: sqlite3.Connection, producto_id: int) -> float:
    p = obtener(con, producto_id)
    if p["stock_cantidad"] <= EPS:
        return 0.0
    return round(p["stock_valor"] / p["stock_cantidad"], 4)


# ------------------------------------------------------------------ asiento
def _asiento(con, p, tipo, valor, fecha, concepto, referencia, contrapartida, usuario) -> int:
    exi = p["cuenta_existencias"]
    if tipo == "ENTRADA":
        lineas = [Linea(exi, debe=valor), Linea(contrapartida, haber=valor)]
    elif tipo == "SALIDA":
        lineas = [Linea(p["cuenta_coste"], debe=valor), Linea(exi, haber=valor)]
    else:  # AJUSTE: valor con signo (+ sobrante, - merma)
        if valor >= 0:
            lineas = [Linea(exi, debe=valor), Linea(p["cuenta_coste"], haber=valor)]
        else:
            lineas = [Linea(p["cuenta_coste"], debe=-valor), Linea(exi, haber=-valor)]
    for c in (contrapartida,):
        if tipo == "ENTRADA" and con.execute("SELECT 1 FROM cuenta WHERE codigo=?", (c,)).fetchone() is None:
            raise ErrorInventario(f"La cuenta {c} no existe")
    return asientos.registrar(con, fecha, concepto, lineas, referencia=referencia, usuario=usuario,
                              commit=False)


def _registrar_mov(con, producto_id, fecha, tipo, cantidad_signed, coste_unit, valor_signed,
                   concepto, referencia, asiento_id, auto) -> int:
    cur = con.execute(
        "INSERT INTO movimiento_stock (producto_id, fecha, tipo, cantidad, coste_unit, valor, "
        "concepto, referencia, asiento_id, asiento_auto) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (producto_id, fecha, tipo, round(cantidad_signed, 6), round(coste_unit, 6),
         round(valor_signed, 2), concepto, referencia, asiento_id, int(auto)),
    )
    return cur.lastrowid


def _aplicar_stock(con, producto_id, dcant, dvalor):
    con.execute(
        "UPDATE producto SET stock_cantidad = ROUND(stock_cantidad + ?, 6), "
        "stock_valor = ROUND(stock_valor + ?, 2) WHERE id = ?",
        (dcant, dvalor, producto_id),
    )


# ------------------------------------------------------------------ entrada
def entrada(con: sqlite3.Connection, producto_id: int, fecha: str, cantidad: float,
            coste_unitario: float, *, concepto: str | None = None,
            referencia: str | None = None, contrapartida: str = "4000",
            generar_asiento: bool = True, usuario: str = "sistema",
            commit: bool = True) -> int:
    p = obtener(con, producto_id)
    if cantidad <= 0 or coste_unitario < 0:
        raise ErrorInventario("Cantidad debe ser positiva y coste no negativo")
    _fecha(fecha)
    valor = round(cantidad * coste_unitario, 2)
    try:
        asiento_id = None
        if generar_asiento:
            asiento_id = _asiento(con, p, "ENTRADA", valor, fecha,
                                  concepto or f"Entrada almacén {p['sku']}", referencia,
                                  contrapartida, usuario)
        mov_id = _registrar_mov(con, producto_id, fecha, "ENTRADA", cantidad, coste_unitario,
                                valor, concepto, referencia, asiento_id, generar_asiento)
        if p["metodo"] == "FIFO":
            con.execute(
                "INSERT INTO lote (producto_id, fecha, cantidad_inicial, cantidad_restante, "
                "coste_unit, movimiento_id) VALUES (?, ?, ?, ?, ?, ?)",
                (producto_id, fecha, cantidad, cantidad, coste_unitario, mov_id),
            )
        _aplicar_stock(con, producto_id, cantidad, valor)
        auditar(con, "entrada", "producto", producto_id, f"{cantidad} @ {coste_unitario}", usuario)
        if commit:
            con.commit()
    except asientos.ErrorAsiento as e:
        if commit:      # con commit=False la transacción es de quien llama
            con.rollback()
        raise ErrorInventario(str(e)) from e
    except Exception:
        if commit:
            con.rollback()
        raise
    return mov_id


# ------------------------------------------------------------------ salida
def _coste_salida(con, p, cantidad, mov_id_placeholder=None):
    """Devuelve (coste_unit_medio, valor, consumos) para una salida de `cantidad`."""
    disponible = p["stock_cantidad"]
    if cantidad > disponible + EPS:
        raise ErrorInventario(
            f"Stock insuficiente de {p['sku']}: piden {cantidad}, hay {round(disponible, 4)}")
    if p["metodo"] == "PROMEDIO":
        cu = (p["stock_valor"] / disponible) if disponible > EPS else 0.0
        return round(cu, 6), round(cantidad * cu, 2), []
    # FIFO
    restante = cantidad
    valor = 0.0
    consumos = []
    lotes = con.execute(
        "SELECT * FROM lote WHERE producto_id = ? AND cantidad_restante > ? ORDER BY id",
        (p["id"], EPS),
    ).fetchall()
    for lote in lotes:
        if restante <= EPS:
            break
        toma = min(restante, lote["cantidad_restante"])
        valor += toma * lote["coste_unit"]
        consumos.append((lote["id"], toma, lote["coste_unit"]))
        restante -= toma
    if restante > EPS:
        raise ErrorInventario(f"Stock insuficiente en lotes FIFO de {p['sku']}")
    cu = valor / cantidad if cantidad else 0.0
    return round(cu, 6), round(valor, 2), consumos


def salida(con: sqlite3.Connection, producto_id: int, fecha: str, cantidad: float, *,
           concepto: str | None = None, referencia: str | None = None,
           generar_asiento: bool = True, usuario: str = "sistema",
           commit: bool = True) -> int:
    p = obtener(con, producto_id)
    if cantidad <= 0:
        raise ErrorInventario("La cantidad debe ser positiva")
    _fecha(fecha)
    cu, valor, consumos = _coste_salida(con, p, cantidad)
    try:
        asiento_id = None
        if generar_asiento:
            asiento_id = _asiento(con, p, "SALIDA", valor, fecha,
                                  concepto or f"Salida almacén {p['sku']}", referencia, None, usuario)
        mov_id = _registrar_mov(con, producto_id, fecha, "SALIDA", -cantidad, cu, -valor,
                                concepto, referencia, asiento_id, generar_asiento)
        for lote_id, toma, cu_lote in consumos:
            con.execute("UPDATE lote SET cantidad_restante = ROUND(cantidad_restante - ?, 6) "
                        "WHERE id = ?", (toma, lote_id))
            con.execute("INSERT INTO consumo_lote (movimiento_id, lote_id, cantidad, coste_unit) "
                        "VALUES (?, ?, ?, ?)", (mov_id, lote_id, toma, cu_lote))
        _aplicar_stock(con, producto_id, -cantidad, -valor)
        auditar(con, "salida", "producto", producto_id, f"{cantidad} @ {cu}", usuario)
        if commit:
            con.commit()
    except asientos.ErrorAsiento as e:
        if commit:      # con commit=False la transacción es de quien llama
            con.rollback()
        raise ErrorInventario(str(e)) from e
    except Exception:
        if commit:
            con.rollback()
        raise
    return mov_id


# ------------------------------------------------------------------ ajuste
def ajuste(con: sqlite3.Connection, producto_id: int, fecha: str, cantidad_contada: float, *,
           coste_unitario: float | None = None, concepto: str | None = None,
           generar_asiento: bool = True, usuario: str = "sistema",
           commit: bool = True) -> int | None:
    """Regulariza el stock a la cantidad física contada."""
    p = obtener(con, producto_id)
    _fecha(fecha)
    diff = round(cantidad_contada - p["stock_cantidad"], 6)
    if abs(diff) <= EPS:
        return None
    if diff > 0:
        cu = coste_unitario if coste_unitario is not None else coste_medio(con, producto_id)
        cu = cu or 0.0
        valor = round(diff * cu, 2)
    else:
        cu, valor_abs, consumos = _coste_salida(con, p, -diff)
        valor = -valor_abs
    try:
        asiento_id = None
        if generar_asiento:
            asiento_id = _asiento(con, p, "AJUSTE", valor, fecha,
                                  concepto or f"Ajuste inventario {p['sku']}", None, None, usuario)
        mov_id = _registrar_mov(con, producto_id, fecha, "AJUSTE", diff, cu, valor,
                                concepto, None, asiento_id, generar_asiento)
        if p["metodo"] == "FIFO":
            if diff > 0:
                con.execute(
                    "INSERT INTO lote (producto_id, fecha, cantidad_inicial, cantidad_restante, "
                    "coste_unit, movimiento_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (producto_id, fecha, diff, diff, cu, mov_id),
                )
            else:
                for lote_id, toma, cu_lote in consumos:
                    con.execute("UPDATE lote SET cantidad_restante = ROUND(cantidad_restante - ?, 6) "
                                "WHERE id = ?", (toma, lote_id))
                    con.execute("INSERT INTO consumo_lote (movimiento_id, lote_id, cantidad, coste_unit) "
                                "VALUES (?, ?, ?, ?)", (mov_id, lote_id, toma, cu_lote))
        _aplicar_stock(con, producto_id, diff, valor)
        auditar(con, "ajuste", "producto", producto_id, f"{p['stock_cantidad']} -> {cantidad_contada}", usuario)
        if commit:
            con.commit()
    except asientos.ErrorAsiento as e:
        if commit:      # con commit=False la transacción es de quien llama
            con.rollback()
        raise ErrorInventario(str(e)) from e
    except Exception:
        if commit:
            con.rollback()
        raise
    return mov_id


# ------------------------------------------------------------------ consultas
def _fecha(txt):
    try:
        date.fromisoformat(txt)
    except ValueError as e:
        raise ErrorInventario(f"Fecha inválida: {txt}") from e


def kardex(con: sqlite3.Connection, producto_id: int, desde: str | None = None,
           hasta: str | None = None) -> dict:
    p = obtener(con, producto_id)
    sql = "SELECT * FROM movimiento_stock WHERE producto_id = ? AND anulado = 0"
    params: list = [producto_id]
    if desde:
        sql += " AND fecha >= ?"; params.append(desde)
    if hasta:
        sql += " AND fecha <= ?"; params.append(hasta)
    sql += " ORDER BY fecha, id"
    cant = val = 0.0
    filas = []
    for m in con.execute(sql, params):
        cant += m["cantidad"]
        val += m["valor"]
        filas.append({**dict(m), "saldo_cantidad": round(cant, 4), "saldo_valor": round(val, 2)})
    return {"producto": dict(p), "movimientos": filas,
            "saldo_cantidad": round(cant, 4), "saldo_valor": round(val, 2)}


def valoracion(con: sqlite3.Connection, producto_id: int | None = None,
               a_fecha: str | None = None) -> dict:
    """Existencias valoradas. Sin `a_fecha` usa el estado actual (rápido)."""
    filas = []
    total = 0.0
    if a_fecha is None:
        sql = "SELECT * FROM producto WHERE activo = 1"
        params: list = []
        if producto_id is not None:
            sql = "SELECT * FROM producto WHERE id = ?"; params = [producto_id]
        for p in con.execute(sql, params):
            cu = (p["stock_valor"] / p["stock_cantidad"]) if p["stock_cantidad"] > EPS else 0.0
            filas.append({"producto_id": p["id"], "sku": p["sku"], "nombre": p["nombre"],
                          "metodo": p["metodo"], "cantidad": round(p["stock_cantidad"], 4),
                          "coste_medio": round(cu, 4), "valor": round(p["stock_valor"], 2)})
            total += p["stock_valor"]
    else:
        sql = ("SELECT p.id, p.sku, p.nombre, p.metodo, "
               "COALESCE(SUM(m.cantidad), 0) AS cant, COALESCE(SUM(m.valor), 0) AS val "
               "FROM producto p LEFT JOIN movimiento_stock m "
               "  ON m.producto_id = p.id AND m.anulado = 0 AND m.fecha <= ? "
               "WHERE p.activo = 1")
        params = [a_fecha]
        if producto_id is not None:
            sql += " AND p.id = ?"; params.append(producto_id)
        sql += " GROUP BY p.id"
        for r in con.execute(sql, params):
            cu = (r["val"] / r["cant"]) if r["cant"] > EPS else 0.0
            filas.append({"producto_id": r["id"], "sku": r["sku"], "nombre": r["nombre"],
                          "metodo": r["metodo"], "cantidad": round(r["cant"], 4),
                          "coste_medio": round(cu, 4), "valor": round(r["val"], 2)})
            total += r["val"]
    return {"fecha": a_fecha or date.today().isoformat(), "productos": filas,
            "total": round(total, 2)}


def bajo_minimo(con: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT id, sku, nombre, stock_cantidad, stock_minimo FROM producto "
        "WHERE activo = 1 AND stock_minimo > 0 AND stock_cantidad < stock_minimo "
        "ORDER BY sku")]


def cuadre_contable(con: sqlite3.Connection, cuenta_existencias: str = "3000",
                    a_fecha: str | None = None) -> dict:
    """Compara el valor del inventario con el saldo de la cuenta de existencias."""
    tope = a_fecha or date.today().isoformat()
    inv = con.execute(
        "SELECT COALESCE(SUM(valor), 0) AS v FROM movimiento_stock m "
        "JOIN producto p ON p.id = m.producto_id "
        "WHERE m.anulado = 0 AND m.fecha <= ? AND p.cuenta_existencias = ?",
        (tope, cuenta_existencias),
    ).fetchone()["v"]
    contable = con.execute(
        "SELECT COALESCE(SUM(m.debe - m.haber), 0) AS s FROM movimiento m "
        "JOIN asiento a ON a.id = m.asiento_id "
        "WHERE m.cuenta = ? AND a.anulado = 0 AND a.fecha <= ?",
        (cuenta_existencias, tope),
    ).fetchone()["s"]
    return {"cuenta": cuenta_existencias, "fecha": tope,
            "valor_inventario": round(inv, 2), "saldo_contable": round(contable, 2),
            "diferencia": round(inv - contable, 2),
            "cuadra": abs(round(inv - contable, 2)) < 0.01}
