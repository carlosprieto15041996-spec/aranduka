"""Notas de crédito y débito (Paraguay).

Ajustan una factura previa (devoluciones, descuentos, intereses, anulaciones):

    NC de venta (emitida al cliente)   -> baja el crédito y revierte venta + IVA débito
    ND de venta (emitida al cliente)   -> sube el crédito y agrega venta + IVA débito
    NC de compra (recibida del prov.)  -> baja la deuda y revierte gasto + IVA crédito
    ND de compra (recibida del prov.)  -> sube la deuda y agrega gasto + IVA crédito

Los importes se ingresan **con IVA incluido**. Los libros IVA y el formulario 120
suman las ND y restan las NC.
"""
from __future__ import annotations

import sqlite3
from datetime import date

from . import asientos, cartera, config, facturacion_electronica as fe
from .asientos import Linea
from .db import auditar
from .facturas import (CUENTA_CLIENTE, CUENTA_IVA_CREDITO, CUENTA_IVA_DEBITO,
                       CUENTA_PROVEEDOR, Item, _afectacion, calcular_totales)

MOTIVOS = {"DEVOLUCION", "DESCUENTO", "ANULACION", "INTERESES", "AJUSTE", "BONIFICACION"}
# tipo de DE SIFEN
TIPO_DE = {"NC": "05", "ND": "06"}


class ErrorNota(Exception):
    pass


def _tercero(con, tercero_id, tipo):
    t = con.execute("SELECT * FROM tercero WHERE id = ?", (tercero_id,)).fetchone()
    if t is None:
        raise ErrorNota(f"Tercero {tercero_id} no existe")
    esperado = "CLIENTE" if tipo == "VENTA" else "PROVEEDOR"
    if t["tipo"] != esperado:
        raise ErrorNota(f"Una nota de {tipo.lower()} necesita un {esperado.lower()}")
    return t


def registrar(con: sqlite3.Connection, clase: str, tipo: str, tercero_id: int,
              numero: str, fecha: str, items: list[Item | dict], *,
              factura_id: int | None = None, motivo: str = "AJUSTE",
              timbrado: str | None = None, cuenta: str | None = None,
              aplicar_a_documento: bool = True, emitir_de: bool = False,
              usuario: str = "sistema") -> int:
    clase = clase.upper()
    tipo = tipo.upper()
    if clase not in ("NC", "ND"):
        raise ErrorNota(f"Clase inválida: {clase}")
    if tipo not in ("COMPRA", "VENTA"):
        raise ErrorNota(f"Tipo inválido: {tipo}")
    motivo = motivo.upper()
    if motivo not in MOTIVOS:
        raise ErrorNota(f"Motivo inválido: {motivo}")
    items = [Item(**it) if isinstance(it, dict) else it for it in items]
    if not items:
        raise ErrorNota("La nota no tiene ítems")
    try:
        date.fromisoformat(fecha)
    except ValueError as e:
        raise ErrorNota(f"Fecha inválida: {fecha}") from e
    try:
        asientos.verificar_iva_abierto(con, fecha, "cargar")
    except asientos.ErrorAsiento as e:
        raise ErrorNota(str(e)) from e

    t = _tercero(con, tercero_id, tipo)
    dec = config.get_int(con, "moneda_decimales", 2)
    tot = calcular_totales(items, dec)
    if tot["total"] <= 0:
        raise ErrorNota("El total de la nota debe ser positivo")

    fac = None
    if factura_id is not None:
        fac = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
        if fac is None:
            raise ErrorNota(f"Factura {factura_id} no existe")
        if fac["tipo"] != tipo:
            raise ErrorNota("La nota y la factura son de tipos distintos")
        if fac["subtipo"] != "LOCAL":
            raise ErrorNota(
                "No se pueden emitir NC/ND contra facturas de importación o "
                "servicio del exterior en esta versión")
        if fac["estado"] == "ANULADA":
            # antes la nota "revivía" la cuenta a cobrar/pagar de una factura
            # ya anulada (el documento volvía a PENDIENTE)
            raise ErrorNota("La factura está anulada: no admite notas de crédito ni débito")
        if clase == "NC":
            # se suman las notas vigentes: varias NC chicas tampoco pueden
            # devolver más de lo facturado (más las ND que lo aumentaron)
            previo = con.execute(
                "SELECT COALESCE(SUM(CASE WHEN clase = 'NC' THEN total ELSE -total END), 0) "
                "FROM nota WHERE factura_id = ? AND estado != 'ANULADA'",
                (factura_id,)).fetchone()[0]
            disponible = round(fac["total"] - previo, dec)
            if tot["total"] > disponible + 0.005:
                raise ErrorNota(
                    "Una NC no puede superar el total de la factura" if previo == 0 else
                    f"Las notas de crédito superarían el total de la factura "
                    f"(queda {disponible:,.0f} por acreditar)".replace(",", "."))
        cuenta = cuenta or fac["cuenta"]
    cuenta = cuenta or ("7000" if tipo == "VENTA" else "6000")
    # la nota corrige a su factura: hereda el centro de costo para que el
    # informe por centro muestre la venta/compra neta de la corrección
    centro = fac["centro_costo"] if fac is not None and cuenta == fac["cuenta"] else None

    base = round(tot["gravado_10"] + tot["gravado_5"] + tot["exento"] + tot["exportacion"], dec)
    iva = round(tot["iva_10"] + tot["iva_5"], dec)
    signo = -1 if clase == "NC" else 1     # NC revierte, ND agrega
    concepto = f"{'Nota de crédito' if clase=='NC' else 'Nota de débito'} {tipo.lower()} {numero} - {t['nombre']}"

    # cuenta de contrapartida del tercero
    cta_tercero = t["cuenta"] or (CUENTA_CLIENTE if tipo == "VENTA" else CUENTA_PROVEEDOR)
    cta_iva = CUENTA_IVA_DEBITO if tipo == "VENTA" else CUENTA_IVA_CREDITO

    lineas: list[Linea] = []
    if tipo == "VENTA":
        # NC: (D) 7000 base + (D) 4750 iva  / (H) 4300 total   -> reduce crédito
        # ND: (D) 4300 total / (H) 7000 base + (H) 4750 iva     -> aumenta crédito
        if clase == "NC":
            lineas.append(Linea(cuenta, debe=base, centro=centro))
            if iva:
                lineas.append(Linea(cta_iva, debe=iva))
            lineas.append(Linea(cta_tercero, haber=tot["total"], detalle=t["nombre"]))
        else:
            lineas.append(Linea(cta_tercero, debe=tot["total"], detalle=t["nombre"]))
            lineas.append(Linea(cuenta, haber=base, centro=centro))
            if iva:
                lineas.append(Linea(cta_iva, haber=iva))
    else:  # COMPRA
        if clase == "NC":
            lineas.append(Linea(cta_tercero, debe=tot["total"], detalle=t["nombre"]))
            lineas.append(Linea(cuenta, haber=base, centro=centro))
            if iva:
                lineas.append(Linea(cta_iva, haber=iva))
        else:
            lineas.append(Linea(cuenta, debe=base, centro=centro))
            if iva:
                lineas.append(Linea(cta_iva, debe=iva))
            lineas.append(Linea(cta_tercero, haber=tot["total"], detalle=t["nombre"]))

    # La nota entra entera o no entra: asiento + ajuste del documento + nota +
    # ítems (+ documento electrónico) van en UNA transacción.
    try:
        aid = asientos.registrar(con, fecha, concepto, lineas, referencia=numero,
                                 usuario=usuario, abrir_ejercicio=True, commit=False)
        nota_id = _registrar_cuerpo(con, aid, clase, tipo, tercero_id, numero, timbrado,
                                    fecha, motivo, tot, items, dec, fac, factura_id, signo,
                                    aplicar_a_documento, emitir_de, t, usuario)
        con.commit()
    except asientos.ErrorAsiento as e:
        con.rollback()
        raise ErrorNota(str(e)) from e
    except Exception:
        con.rollback()
        raise
    return nota_id


def _recalcular_documento(con, documento_id):
    """Recalcula documento.importe/estado desde cero a partir del total de la
    factura y de TODAS las notas activas (estado != ANULADA) que la ajustan.

    Es idempotente y no depende del orden en que se registran o anulan las
    notas -- a diferencia de aplicar un delta incremental sobre el importe ya
    guardado, que pisa el efecto de otras notas vigentes cuando se anula una
    de varias, o intenta guardar un importe <= 0 (viola el CHECK de la tabla)
    cuando una nota cancela el documento por completo.
    """
    fac = con.execute("SELECT total FROM factura WHERE documento_id = ?", (documento_id,)).fetchone()
    if fac is None:
        return
    ajuste = con.execute(
        "SELECT COALESCE(SUM(CASE WHEN clase = 'NC' THEN -total ELSE total END), 0) AS s "
        "FROM nota WHERE documento_id = ? AND estado != 'ANULADA'", (documento_id,)
    ).fetchone()["s"]
    nuevo = round(fac["total"] + ajuste, 2)
    if nuevo <= 0.005:
        con.execute("UPDATE documento SET estado = 'ANULADO' WHERE id = ?", (documento_id,))
        return
    aplicado = con.execute("SELECT COALESCE(SUM(importe),0) AS s FROM aplicacion "
                           "WHERE documento_id = ?", (documento_id,)).fetchone()["s"]
    estado = "SALDADO" if nuevo - aplicado <= 0.005 else ("PARCIAL" if aplicado > 0 else "PENDIENTE")
    con.execute("UPDATE documento SET importe = ?, estado = ? WHERE id = ?", (nuevo, estado, documento_id))


def _registrar_cuerpo(con, aid, clase, tipo, tercero_id, numero, timbrado, fecha, motivo,
                      tot, items, dec, fac, factura_id, signo, aplicar_a_documento,
                      emitir_de, t, usuario):
    doc_id = fac["documento_id"] if (aplicar_a_documento and fac and fac["documento_id"]) else None

    cur = con.execute(
        "INSERT INTO nota (clase, tipo, tercero_id, factura_id, numero, timbrado, fecha, motivo, "
        "gravado_10, iva_10, gravado_5, iva_5, exento, exportacion, total, documento_id, asiento_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (clase, tipo, tercero_id, factura_id, numero, timbrado, fecha, motivo,
         tot["gravado_10"], tot["iva_10"], tot["gravado_5"], tot["iva_5"], tot["exento"],
         tot["exportacion"], tot["total"], doc_id, aid),
    )
    nota_id = cur.lastrowid
    con.executemany(
        "INSERT INTO nota_item (nota_id, descripcion, cantidad, precio_unitario, iva_tasa, "
        "afectacion_iva, importe) VALUES (?,?,?,?,?,?,?)",
        [(nota_id, it.descripcion, it.cantidad, it.precio_unitario, it.iva_tasa,
          _afectacion(it), round(it.cantidad * it.precio_unitario, dec)) for it in items],
    )

    if doc_id is not None:
        _recalcular_documento(con, doc_id)

    if emitir_de and tipo == "VENTA" and fac and fac["de_id"]:
        de_items = [{"descripcion": it.descripcion, "cantidad": it.cantidad,
                     "precio_unitario": it.precio_unitario, "iva": it.iva_tasa} for it in items]
        cdc_fac = con.execute("SELECT cdc FROM documento_electronico WHERE id = ?",
                              (fac["de_id"],)).fetchone()
        de_id = fe.emitir(con, items=de_items, tipo_de=TIPO_DE[clase], fecha_emision=fecha,
                          ruc_receptor=t["nif"], nombre_receptor=t["nombre"],
                          cartera_documento_id=doc_id, motivo=motivo,
                          cdc_asociado=cdc_fac["cdc"] if cdc_fac else None,
                          usuario=usuario, commit=False)
        con.execute("UPDATE nota SET de_id = ? WHERE id = ?", (de_id, nota_id))
        try:
            fe.transmitir(con, de_id, usuario=usuario, commit=False)
        except fe.DEPendiente:
            pass        # la SET no respondió: la nota sigue y el DE queda pendiente

    auditar(con, "registrar", "nota", nota_id, f"{clase} {tipo} {numero} {tot['total']}", usuario)
    return nota_id


def obtener(con: sqlite3.Connection, nota_id: int) -> dict:
    n = con.execute("SELECT * FROM nota WHERE id = ?", (nota_id,)).fetchone()
    if n is None:
        raise ErrorNota(f"Nota {nota_id} no existe")
    t = con.execute("SELECT nombre, nif FROM tercero WHERE id = ?", (n["tercero_id"],)).fetchone()
    items = con.execute("SELECT descripcion, cantidad, precio_unitario, iva_tasa, afectacion_iva, importe "
                        "FROM nota_item WHERE nota_id = ? ORDER BY id", (nota_id,)).fetchall()
    return {**dict(n), "tercero": t["nombre"], "tercero_nif": t["nif"],
            "items": [dict(i) for i in items]}


def listar(con: sqlite3.Connection, tipo: str | None = None, clase: str | None = None,
           desde: str | None = None, hasta: str | None = None, *, orden: str = "asc") -> list[dict]:
    sql = ("SELECT n.id, n.clase, n.tipo, n.numero, n.fecha, n.motivo, n.total, "
           "n.factura_id, n.estado, n.de_id, t.nombre AS tercero "
           "FROM nota n JOIN tercero t ON t.id = n.tercero_id WHERE 1=1")
    params: list = []
    for campo, val in (("n.tipo", tipo), ("n.clase", clase)):
        if val:
            sql += f" AND {campo} = ?"; params.append(val.upper())
    if desde:
        sql += " AND n.fecha >= ?"; params.append(desde)
    if hasta:
        sql += " AND n.fecha <= ?"; params.append(hasta)
    dir_ = "DESC" if str(orden).lower().startswith("desc") else "ASC"
    sql += f" ORDER BY n.fecha {dir_}, n.numero {dir_}, n.id {dir_}"
    return [dict(r) for r in con.execute(sql, params)]


def anular(con: sqlite3.Connection, nota_id: int, fecha: str | None = None,
           usuario: str = "sistema") -> None:
    n = con.execute("SELECT * FROM nota WHERE id = ?", (nota_id,)).fetchone()
    if n is None:
        raise ErrorNota(f"Nota {nota_id} no existe")
    if n["estado"] == "ANULADA":
        raise ErrorNota("La nota ya está anulada")
    try:
        asientos.verificar_ejercicio_abierto(con, n["fecha"], "anular")
        asientos.verificar_iva_abierto(con, n["fecha"], "anular")
    except asientos.ErrorAsiento as e:
        raise ErrorNota(str(e)) from e
    try:
        if n["asiento_id"]:
            asientos.anular(con, n["asiento_id"], fecha, usuario=usuario, commit=False)
        con.execute("UPDATE nota SET estado = 'ANULADA' WHERE id = ?", (nota_id,))
        if n["documento_id"]:
            _recalcular_documento(con, n["documento_id"])
        auditar(con, "anular", "nota", nota_id, n["numero"], usuario)
        con.commit()
    except asientos.ErrorAsiento as e:
        con.rollback()
        raise ErrorNota(str(e)) from e
    except Exception:
        con.rollback()
        raise
