"""Carga de facturas de compra y de venta (Paraguay).

Una factura genera:
  - su asiento contable (con el IVA desglosado 10% / 5% / exentas),
  - el documento en cuentas por cobrar / por pagar,
  - opcionalmente el cobro/pago inmediato (condición CONTADO),
  - opcionalmente el documento electrónico (SIFEN) para las ventas.

Los precios se ingresan **con IVA incluido** (criterio habitual en Paraguay).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from . import asientos, cartera, config, facturacion_electronica as fe
from .asientos import Linea
from .db import auditar

IVA_10 = 0.10
IVA_5 = 0.05

CUENTA_CLIENTE = "4300"
CUENTA_PROVEEDOR = "4000"
CUENTA_IVA_CREDITO = "4700"
CUENTA_IVA_DEBITO = "4750"
CUENTA_VENTA_DEF = "7000"
CUENTA_COMPRA_DEF = "6000"


class ErrorFactura(Exception):
    pass


@dataclass
class Item:
    descripcion: str
    precio_unitario: float          # con IVA incluido
    cantidad: float = 1
    iva_tasa: float = IVA_10        # 0.10 / 0.05 / 0


def _dec(con):
    return config.get_int(con, "moneda_decimales", 2)


def calcular_totales(items: list[Item], dec: int = 0) -> dict:
    g10 = i10 = g5 = i5 = ex = tot = 0.0
    for it in items:
        bruto = it.cantidad * it.precio_unitario
        tot += bruto
        if abs(it.iva_tasa - IVA_10) < 1e-6:
            base = bruto / 1.10
            g10 += base
            i10 += bruto - base
        elif abs(it.iva_tasa - IVA_5) < 1e-6:
            base = bruto / 1.05
            g5 += base
            i5 += bruto - base
        else:
            ex += bruto
    r = lambda x: round(x, dec)
    return {"gravado_10": r(g10), "iva_10": r(i10), "gravado_5": r(g5), "iva_5": r(i5),
            "exento": r(ex), "total": r(tot)}


def _tercero(con, tercero_id, tipo):
    t = con.execute("SELECT * FROM tercero WHERE id = ?", (tercero_id,)).fetchone()
    if t is None:
        raise ErrorFactura(f"Tercero {tercero_id} no existe")
    esperado = "CLIENTE" if tipo == "VENTA" else "PROVEEDOR"
    if t["tipo"] != esperado:
        raise ErrorFactura(f"La factura de {tipo.lower()} necesita un {esperado.lower()}")
    return t


def registrar(con: sqlite3.Connection, tipo: str, tercero_id: int, numero: str, fecha: str,
              items: list[Item | dict], *, timbrado: str | None = None,
              condicion: str = "CONTADO", cuenta: str | None = None,
              pagar_inmediato: bool | None = None, cuenta_tesoreria: str = "5720",
              emitir_de: bool = False, origen: str = "MANUAL", imagen: str | None = None,
              usuario: str = "sistema") -> int:
    tipo = tipo.upper()
    if tipo not in ("COMPRA", "VENTA"):
        raise ErrorFactura(f"Tipo inválido: {tipo}")
    condicion = condicion.upper()
    items = [Item(**it) if isinstance(it, dict) else it for it in items]
    if not items:
        raise ErrorFactura("La factura no tiene ítems")
    try:
        date.fromisoformat(fecha)
    except ValueError as e:
        raise ErrorFactura(f"Fecha inválida: {fecha}") from e

    t = _tercero(con, tercero_id, tipo)
    dec = _dec(con)
    tot = calcular_totales(items, dec)
    if tot["total"] <= 0:
        raise ErrorFactura("El total de la factura debe ser positivo")

    cuenta = cuenta or (CUENTA_VENTA_DEF if tipo == "VENTA" else CUENTA_COMPRA_DEF)
    if con.execute("SELECT 1 FROM cuenta WHERE codigo = ?", (cuenta,)).fetchone() is None:
        raise ErrorFactura(f"La cuenta {cuenta} no existe")

    base = round(tot["gravado_10"] + tot["gravado_5"] + tot["exento"], dec)
    iva = round(tot["iva_10"] + tot["iva_5"], dec)
    concepto = f"Factura {tipo.lower()} {numero} - {t['nombre']}"

    if tipo == "VENTA":
        lineas = [Linea(CUENTA_CLIENTE, debe=tot["total"], detalle=t["nombre"]),
                  Linea(cuenta, haber=base)]
        if iva:
            lineas.append(Linea(CUENTA_IVA_DEBITO, haber=iva, detalle="IVA débito fiscal"))
        sentido = "COBRAR"
    else:
        lineas = [Linea(cuenta, debe=base)]
        if iva:
            lineas.append(Linea(CUENTA_IVA_CREDITO, debe=iva, detalle="IVA crédito fiscal"))
        lineas.append(Linea(CUENTA_PROVEEDOR, haber=tot["total"], detalle=t["nombre"]))
        sentido = "PAGAR"

    aid = asientos.registrar(con, fecha, concepto, lineas, referencia=numero, usuario=usuario)

    try:
        doc_id = cartera.registrar_documento(
            con, tercero_id, numero, fecha, tot["total"], sentido=sentido,
            asiento_id=aid, generar_asiento=False, usuario=usuario)
    except cartera.ErrorCartera as e:
        raise ErrorFactura(str(e)) from e

    cur = con.execute(
        "INSERT INTO factura (tipo, tercero_id, numero, timbrado, fecha, condicion, "
        "gravado_10, iva_10, gravado_5, iva_5, exento, total, cuenta, documento_id, "
        "asiento_id, origen, imagen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tipo, tercero_id, numero, timbrado, fecha, condicion,
         tot["gravado_10"], tot["iva_10"], tot["gravado_5"], tot["iva_5"], tot["exento"],
         tot["total"], cuenta, doc_id, aid, origen, imagen),
    )
    factura_id = cur.lastrowid
    con.executemany(
        "INSERT INTO factura_item (factura_id, descripcion, cantidad, precio_unitario, "
        "iva_tasa, importe) VALUES (?,?,?,?,?,?)",
        [(factura_id, it.descripcion, it.cantidad, it.precio_unitario, it.iva_tasa,
          round(it.cantidad * it.precio_unitario, dec)) for it in items],
    )

    if pagar_inmediato is None:
        pagar_inmediato = condicion == "CONTADO"
    if pagar_inmediato:
        medio = "banco" if cuenta_tesoreria == "5720" else "caja"
        cartera.aplicar(con, doc_id, tot["total"], fecha, medio=medio,
                        cuenta_tesoreria=cuenta_tesoreria, usuario=usuario)

    if emitir_de and tipo == "VENTA":
        de_items = [{"descripcion": it.descripcion, "cantidad": it.cantidad,
                     "precio_unitario": it.precio_unitario, "iva": it.iva_tasa}
                    for it in items]
        de_id = fe.emitir_desde_documento(con, doc_id, items=de_items, usuario=usuario)
        fe.transmitir(con, de_id, usuario=usuario)
        con.execute("UPDATE factura SET de_id = ? WHERE id = ?", (de_id, factura_id))

    auditar(con, "registrar", "factura", factura_id, f"{tipo} {numero} {tot['total']}", usuario)
    con.commit()
    return factura_id


def obtener(con: sqlite3.Connection, factura_id: int) -> dict:
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    t = con.execute("SELECT nombre, nif FROM tercero WHERE id = ?", (f["tercero_id"],)).fetchone()
    items = con.execute("SELECT descripcion, cantidad, precio_unitario, iva_tasa, importe "
                        "FROM factura_item WHERE factura_id = ? ORDER BY id", (factura_id,)).fetchall()
    pend = con.execute(
        "SELECT d.importe - COALESCE((SELECT SUM(importe) FROM aplicacion WHERE documento_id=d.id),0) AS p, "
        "d.estado FROM documento d WHERE d.id = ?", (f["documento_id"],)).fetchone()
    return {**dict(f), "tercero": t["nombre"], "tercero_nif": t["nif"],
            "items": [dict(i) for i in items],
            "pendiente": round(pend["p"], 2) if pend else None,
            "estado_cobro": pend["estado"] if pend else None}


def listar(con: sqlite3.Connection, tipo: str | None = None, desde: str | None = None,
           hasta: str | None = None, *, orden: str = "asc") -> list[dict]:
    """Lista las facturas ordenadas por fecha (cronológico, como un libro).
    `orden='desc'` para ver primero las más recientes."""
    sql = ("SELECT f.id, f.tipo, f.numero, f.fecha, f.condicion, f.total, f.iva_10, f.iva_5, "
           "f.estado, f.origen, f.de_id, t.nombre AS tercero "
           "FROM factura f JOIN tercero t ON t.id = f.tercero_id WHERE 1=1")
    params: list = []
    if tipo:
        sql += " AND f.tipo = ?"; params.append(tipo.upper())
    if desde:
        sql += " AND f.fecha >= ?"; params.append(desde)
    if hasta:
        sql += " AND f.fecha <= ?"; params.append(hasta)
    dir_ = "DESC" if str(orden).lower().startswith("desc") else "ASC"
    sql += f" ORDER BY f.fecha {dir_}, f.numero {dir_}, f.id {dir_}"
    return [dict(r) for r in con.execute(sql, params)]


def anular(con: sqlite3.Connection, factura_id: int, fecha: str | None = None,
           usuario: str = "sistema") -> None:
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    if f["estado"] == "ANULADA":
        raise ErrorFactura("La factura ya está anulada")
    if con.execute("SELECT 1 FROM aplicacion WHERE documento_id = ?", (f["documento_id"],)).fetchone():
        raise ErrorFactura("No se puede anular: la factura tiene cobros/pagos aplicados")
    if f["asiento_id"]:
        asientos.anular(con, f["asiento_id"], fecha, usuario=usuario)
    con.execute("UPDATE documento SET estado = 'ANULADO' WHERE id = ?", (f["documento_id"],))
    con.execute("UPDATE factura SET estado = 'ANULADA' WHERE id = ?", (factura_id,))
    auditar(con, "anular", "factura", factura_id, f["numero"], usuario)
    con.commit()


def _sin_movimientos(con, f) -> None:
    if f["estado"] == "ANULADA":
        raise ErrorFactura("La factura está anulada")
    if f["de_id"]:
        raise ErrorFactura("La factura ya tiene documento electrónico emitido; anulala y emití una nueva")
    if con.execute("SELECT 1 FROM aplicacion WHERE documento_id = ?", (f["documento_id"],)).fetchone():
        raise ErrorFactura("La factura tiene cobros/pagos aplicados; quitalos antes de editar o borrar")


def eliminar(con: sqlite3.Connection, factura_id: int, usuario: str = "sistema") -> None:
    """Borra una factura sin movimientos (sin cobros/pagos ni e-factura) y su asiento."""
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    _sin_movimientos(con, f)
    con.execute("DELETE FROM factura_item WHERE factura_id = ?", (factura_id,))
    con.execute("DELETE FROM factura WHERE id = ?", (factura_id,))
    con.execute("DELETE FROM documento WHERE id = ?", (f["documento_id"],))
    if f["asiento_id"]:
        con.execute("DELETE FROM movimiento WHERE asiento_id = ?", (f["asiento_id"],))
        con.execute("DELETE FROM asiento WHERE id = ?", (f["asiento_id"],))
    auditar(con, "eliminar", "factura", factura_id, f"{f['tipo']} {f['numero']}", usuario)
    con.commit()


def editar(con: sqlite3.Connection, factura_id: int, *, tercero_id: int, numero: str,
           fecha: str, items: list[Item | dict], timbrado: str | None = None,
           condicion: str = "CONTADO", cuenta: str | None = None,
           emitir_de: bool = False, usuario: str = "sistema") -> int:
    """Reemplaza una factura sin movimientos: la borra y la vuelve a registrar."""
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorFactura(f"Factura {factura_id} no existe")
    _sin_movimientos(con, f)
    tipo, origen, imagen = f["tipo"], f["origen"], f["imagen"]
    eliminar(con, factura_id, usuario=usuario)
    return registrar(con, tipo, tercero_id, numero, fecha, items, timbrado=timbrado,
                     condicion=condicion, cuenta=cuenta, emitir_de=emitir_de,
                     origen=origen, imagen=imagen, usuario=usuario)
