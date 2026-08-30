"""Retenciones de IVA y de renta a terceros (Paraguay).

Dos sentidos:

* **PRACTICADA** — la empresa, designada *agente de retención* por la SET, retiene al
  proveedor una parte del IVA (y opcionalmente de la renta) al pagarle, y le entrega un
  *comprobante de retención*. Ese importe se ingresa después a la SET.
  Asiento: D proveedor / H `4752` ret. IVA a pagar / H `4753` ret. renta a pagar.
* **SUFRIDA** — un cliente nos retiene al pagarnos y nos entrega su comprobante. Para
  nosotros es un anticipo a favor (crédito contra el IVA / la renta a pagar).
  Asiento: D `4770` ret. IVA sufrida / D `4771` ret. renta sufrida / H cliente.
"""
from __future__ import annotations

import sqlite3
from datetime import date

from . import config
from .asientos import Linea, registrar as _asiento
from .db import auditar

CTA_RET_IVA_PAGAR = "4752"
CTA_RET_RENTA_PAGAR = "4753"
CTA_RET_IVA_SUFRIDA = "4770"
CTA_RET_RENTA_SUFRIDA = "4771"


class ErrorRetencion(Exception):
    pass


def tasas(con) -> dict:
    return {
        "iva": config.get_float(con, "py_ret_iva_tasa", 0.30),
        "renta": config.get_float(con, "py_ret_renta_tasa", 0.0),
        "es_agente": config.get(con, "es_agente_retencion", "0") == "1",
    }


def calcular(con, *, iva_factura: float = 0.0, base_renta: float = 0.0,
             tasa_iva: float | None = None, tasa_renta: float | None = None) -> dict:
    """Importes de retención a partir del IVA de la factura y/o la base de renta."""
    t = tasas(con)
    ti = t["iva"] if tasa_iva is None else tasa_iva
    tr = t["renta"] if tasa_renta is None else tasa_renta
    ret_iva = round((iva_factura or 0.0) * ti, config.decimales(con))
    ret_renta = round((base_renta or 0.0) * tr, config.decimales(con))
    return {"iva": ret_iva, "renta": ret_renta, "total": round(ret_iva + ret_renta, config.decimales(con)),
            "tasa_iva": ti, "tasa_renta": tr}


def _tercero(con, tercero_id):
    fila = con.execute("SELECT * FROM tercero WHERE id = ?", (tercero_id,)).fetchone()
    if fila is None:
        raise ErrorRetencion(f"El tercero {tercero_id} no existe")
    return fila


def registrar(con, sentido: str, tercero_id: int, fecha: str, *,
              ret_iva: float = 0.0, ret_renta: float = 0.0, base: float = 0.0,
              tasa_iva: float | None = None, tasa_renta: float | None = None,
              numero: str | None = None, timbrado: str | None = None,
              factura_id: int | None = None, documento_id: int | None = None,
              aplicacion_id: int | None = None, asiento_id: int | None = None,
              generar_asiento: bool = True, usuario: str = "sistema") -> list[int]:
    """Registra la(s) retención(es). Si no se pasa `asiento_id`, genera uno propio.

    Devuelve los ids de las filas `retencion` creadas (una por tipo con importe > 0).
    """
    sentido = sentido.upper()
    if sentido not in ("PRACTICADA", "SUFRIDA"):
        raise ErrorRetencion("sentido debe ser PRACTICADA o SUFRIDA")
    t = _tercero(con, tercero_id)
    ret_iva = round(ret_iva or 0.0, config.decimales(con))
    ret_renta = round(ret_renta or 0.0, config.decimales(con))
    if ret_iva <= 0 and ret_renta <= 0:
        raise ErrorRetencion("La retención no tiene importe")

    asiento_auto = 0
    if asiento_id is None and generar_asiento:
        asiento_auto = 1
        cta_tercero = t["cuenta"] or ("4300" if t["tipo"] == "CLIENTE" else "4000")
        total = round(ret_iva + ret_renta, config.decimales(con))
        if sentido == "PRACTICADA":
            lineas = [Linea(cta_tercero, debe=total)]
            if ret_iva > 0:
                lineas.append(Linea(CTA_RET_IVA_PAGAR, haber=ret_iva))
            if ret_renta > 0:
                lineas.append(Linea(CTA_RET_RENTA_PAGAR, haber=ret_renta))
            concepto = f"Retención practicada a {t['nombre']}"
        else:
            lineas = []
            if ret_iva > 0:
                lineas.append(Linea(CTA_RET_IVA_SUFRIDA, debe=ret_iva))
            if ret_renta > 0:
                lineas.append(Linea(CTA_RET_RENTA_SUFRIDA, debe=ret_renta))
            lineas.append(Linea(cta_tercero, haber=total))
            concepto = f"Retención sufrida de {t['nombre']}"
        asiento_id = _asiento(con, fecha, concepto, lineas,
                              referencia=numero or "RET", usuario=usuario)

    _tc = tasas(con)
    tv = _tc["iva"] if tasa_iva is None else tasa_iva
    tr = _tc["renta"] if tasa_renta is None else tasa_renta
    ids = []
    for tipo, importe, tasa in (("IVA", ret_iva, tv), ("RENTA", ret_renta, tr)):
        if importe <= 0:
            continue
        base_tipo = round(importe / tasa, config.decimales(con)) if tasa else (base or importe)
        cur = con.execute(
            "INSERT INTO retencion (sentido, tipo, tercero_id, factura_id, documento_id, "
            "aplicacion_id, fecha, numero, timbrado, base, tasa, importe, asiento_id, asiento_auto) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sentido, tipo, tercero_id, factura_id, documento_id, aplicacion_id, fecha,
             numero, timbrado, base_tipo, tasa, importe, asiento_id, asiento_auto),
        )
        ids.append(cur.lastrowid)
        auditar(con, "registrar", "retencion", cur.lastrowid,
                f"{sentido} {tipo} {importe} tercero={tercero_id}", usuario)
    con.commit()
    return ids


def listar(con, *, sentido: str | None = None, desde: str | None = None,
           hasta: str | None = None, orden: str = "asc") -> list[dict]:
    sql = ("SELECT r.*, t.nombre AS tercero, t.nif "
           "FROM retencion r JOIN tercero t ON t.id = r.tercero_id WHERE 1=1")
    params: list = []
    if sentido:
        sql += " AND r.sentido = ?"; params.append(sentido.upper())
    if desde:
        sql += " AND r.fecha >= ?"; params.append(desde)
    if hasta:
        sql += " AND r.fecha <= ?"; params.append(hasta)
    d = "DESC" if orden == "desc" else "ASC"
    sql += f" ORDER BY r.fecha {d}, r.id {d}"
    return [dict(x) for x in con.execute(sql, params).fetchall()]


def anular(con, retencion_id: int, fecha: str | None = None, usuario: str = "sistema") -> None:
    from . import asientos
    r = con.execute("SELECT * FROM retencion WHERE id = ?", (retencion_id,)).fetchone()
    if r is None:
        raise ErrorRetencion(f"La retención {retencion_id} no existe")
    if r["estado"] == "ANULADA":
        raise ErrorRetencion("La retención ya está anulada")
    if not r["asiento_auto"] and r["aplicacion_id"]:
        raise ErrorRetencion(
            "Esta retención forma parte de un cobro/pago; anulá ese cobro/pago para revertirla")
    # solo se revierte el asiento si la retención lo generó ella misma (no si comparte
    # el asiento de un cobro/pago) y ninguna otra retención viva lo usa
    otras = con.execute(
        "SELECT COUNT(*) FROM retencion WHERE asiento_id = ? AND id != ? AND estado = 'REGISTRADA'",
        (r["asiento_id"], retencion_id)).fetchone()[0]
    if r["asiento_auto"] and r["asiento_id"] and not otras:
        try:
            asientos.anular(con, r["asiento_id"], fecha or date.today().isoformat(), usuario=usuario)
        except asientos.ErrorAsiento as e:
            raise ErrorRetencion(f"No se pudo anular el asiento: {e}") from e
    con.execute("UPDATE retencion SET estado = 'ANULADA' WHERE id = ?", (retencion_id,))
    auditar(con, "anular", "retencion", retencion_id, r["numero"] or "", usuario)
    con.commit()


def libro(con, periodo: str, sentido: str) -> dict:
    """Libro de retenciones del período (AAAA-MM) por sentido."""
    ini, fin = periodo + "-01", periodo + "-31"
    filas = listar(con, sentido=sentido, desde=ini, hasta=fin)
    vivas = [f for f in filas if f["estado"] == "REGISTRADA"]
    tot = {
        "iva": round(sum(f["importe"] for f in vivas if f["tipo"] == "IVA"), config.decimales(con)),
        "renta": round(sum(f["importe"] for f in vivas if f["tipo"] == "RENTA"), config.decimales(con)),
    }
    tot["total"] = round(tot["iva"] + tot["renta"], config.decimales(con))
    return {"periodo": periodo, "sentido": sentido.upper(), "filas": filas, "totales": tot}
