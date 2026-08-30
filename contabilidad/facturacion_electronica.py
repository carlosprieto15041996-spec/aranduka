"""Facturación electrónica de Paraguay (SIFEN).

Genera el Documento Electrónico (DE): calcula el CDC de 44 dígitos, arma un XML
con la estructura de SIFEN (subconjunto representativo) y lo transmite mediante
un `Transmisor`.

`TransmisorSimulado` aprueba localmente (para desarrollo y pruebas). Para
producción hay que implementar un transmisor real: firma digital XAdES con el
certificado del emisor + envío al web service de la SET (rEnviDe / consultas) y
generar el KuDE (representación gráfica) definitivo. Esa parte necesita
certificado y credenciales, por lo que queda fuera de este módulo.
"""
from __future__ import annotations

import html
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from . import config
from .db import auditar
from .ruc import digito_verificador

TIPOS_DE = {
    "01": "Factura electrónica",
    "04": "Autofactura electrónica",
    "05": "Nota de crédito electrónica",
    "06": "Nota de débito electrónica",
    "07": "Nota de remisión electrónica",
}


class ErrorFE(Exception):
    pass


# --------------------------------------------------------------- emisor
def emisor_config(con: sqlite3.Connection) -> dict:
    c = {k: config.get(con, k) for k in (
        "fe_ruc", "fe_dv", "fe_razon_social", "fe_timbrado", "fe_establecimiento",
        "fe_punto", "fe_tipo_contribuyente", "fe_tipo_emision", "fe_ambiente")}
    faltan = [k for k, v in c.items() if not v]
    if faltan:
        raise ErrorFE(f"Faltan parámetros del emisor: {', '.join(faltan)}")
    return c


# --------------------------------------------------------------- CDC
def generar_cdc(tipo_de: str, ruc_emisor: str, dv_emisor: str, establecimiento: str,
                punto: str, numero: str, tipo_contribuyente: str, fecha_emision: str,
                tipo_emision: str, codigo_seguridad: str) -> str:
    """CDC = 43 dígitos + 1 dígito verificador (módulo 11)."""
    cuerpo = (
        f"{int(tipo_de):02d}"
        f"{int(ruc_emisor):08d}"
        f"{int(dv_emisor):01d}"
        f"{int(establecimiento):03d}"
        f"{int(punto):03d}"
        f"{int(numero):07d}"
        f"{int(tipo_contribuyente):01d}"
        f"{fecha_emision.replace('-', '')}"
        f"{int(tipo_emision):01d}"
        f"{int(codigo_seguridad):09d}"
    )
    if len(cuerpo) != 43:
        raise ErrorFE(f"Cuerpo del CDC con longitud {len(cuerpo)}, se esperaban 43")
    return cuerpo + str(digito_verificador(cuerpo))


def validar_cdc(cdc: str) -> bool:
    cdc = "".join(ch for ch in str(cdc) if ch.isdigit())
    return len(cdc) == 44 and digito_verificador(cdc[:43]) == int(cdc[43])


# --------------------------------------------------------------- numeración
def proximo_numero(con: sqlite3.Connection, tipo_de: str, establecimiento: str,
                   punto: str) -> str:
    fila = con.execute(
        "SELECT MAX(CAST(numero AS INTEGER)) AS n FROM documento_electronico "
        "WHERE tipo_de = ? AND establecimiento = ? AND punto = ?",
        (tipo_de, establecimiento, punto),
    ).fetchone()
    return f"{(fila['n'] or 0) + 1:07d}"


# --------------------------------------------------------------- XML
def _xml(emisor, de: dict, items: list[dict]) -> str:
    def e(x):
        return html.escape(str(x), quote=True)

    tasas = {}
    for it in items:
        tasas.setdefault(it["iva"], {"gravado": 0.0, "iva": 0.0})
    total_general = sum(it["cantidad"] * it["precio_unitario"] for it in items)
    total_iva = 0.0
    filas_items = []
    for it in items:
        bruto = round(it["cantidad"] * it["precio_unitario"], 2)
        tasa = it["iva"]
        # IVA incluido en el precio (criterio habitual en PY)
        iva_monto = round(bruto - bruto / (1 + tasa), 2) if tasa else 0.0
        total_iva += iva_monto
        filas_items.append(
            f"    <gCamItem><dCodInt>{e(it.get('codigo','') )}</dCodInt>"
            f"<dDesProSer>{e(it['descripcion'])}</dDesProSer>"
            f"<dCantProSer>{it['cantidad']:g}</dCantProSer>"
            f"<gValorItem><dPUniProSer>{it['precio_unitario']:.2f}</dPUniProSer>"
            f"<dTotBruOpeItem>{bruto:.2f}</dTotBruOpeItem></gValorItem>"
            f"<gCamIVA><dTasaIVA>{int(tasa*100)}</dTasaIVA>"
            f"<dLiqIVAItem>{iva_monto:.2f}</dLiqIVAItem></gCamIVA></gCamItem>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rDE xmlns="http://ekuatia.set.gov.py/sifen/xsd">\n'
        f'  <DE Id="{de["cdc"]}">\n'
        f'    <dDVId>{de["cdc"][-1]}</dDVId>\n'
        f'    <dFecFirma>{datetime.now().isoformat(timespec="seconds")}</dFecFirma>\n'
        '    <gOpeDE><iTipEmi>' + e(emisor["fe_tipo_emision"]) + '</iTipEmi>'
        f'<dCodSeg>{de["codigo_seguridad"]}</dCodSeg></gOpeDE>\n'
        f'    <gTimb><iTiDE>{e(de["tipo_de"])}</iTiDE>'
        f'<dNumTim>{e(de["timbrado"])}</dNumTim>'
        f'<dEst>{e(de["establecimiento"])}</dEst><dPunExp>{e(de["punto"])}</dPunExp>'
        f'<dNumDoc>{e(de["numero"])}</dNumDoc></gTimb>\n'
        f'    <gDatGralOpe><dFeEmiDE>{e(de["fecha_emision"])}</dFeEmiDE>\n'
        f'      <gEmis><dRucEm>{e(emisor["fe_ruc"])}-{e(emisor["fe_dv"])}</dRucEm>'
        f'<dNomEmi>{e(emisor["fe_razon_social"])}</dNomEmi></gEmis>\n'
        f'      <gDatRec><dRucRec>{e(de.get("ruc_receptor") or "SIN RUC")}</dRucRec>'
        f'<dNomRec>{e(de.get("nombre_receptor") or "Consumidor final")}</dNomRec></gDatRec>\n'
        '    </gDatGralOpe>\n'
        '    <gDtipDE>\n' + "\n".join(filas_items) + '\n    </gDtipDE>\n'
        f'    <gTotSub><dTotOpe>{total_general:.2f}</dTotOpe>'
        f'<dTotIVA>{total_iva:.2f}</dTotIVA>'
        f'<dTotGralOpe>{total_general:.2f}</dTotGralOpe></gTotSub>\n'
        '  </DE>\n'
        '</rDE>\n'
    )


# --------------------------------------------------------------- emisión
def emitir(con: sqlite3.Connection, *, items: list[dict], tipo_de: str = "01",
          fecha_emision: str | None = None, ruc_receptor: str | None = None,
          nombre_receptor: str | None = None, cartera_documento_id: int | None = None,
          codigo_seguridad: str | None = None, usuario: str = "sistema") -> int:
    if tipo_de not in TIPOS_DE:
        raise ErrorFE(f"Tipo de documento electrónico inválido: {tipo_de}")
    if not items:
        raise ErrorFE("El documento electrónico necesita al menos un ítem")
    emisor = emisor_config(con)
    est, punto = emisor["fe_establecimiento"], emisor["fe_punto"]
    numero = proximo_numero(con, tipo_de, est, punto)
    fecha_emision = fecha_emision or date.today().isoformat()
    codigo_seguridad = codigo_seguridad or f"{secrets.randbelow(10**9):09d}"

    for it in items:
        it.setdefault("iva", config.get_float(con, "py_iva_general", 0.10))
        it.setdefault("cantidad", 1)
        it["cantidad"] = float(it["cantidad"])
        it["precio_unitario"] = float(it["precio_unitario"])

    cdc = generar_cdc(tipo_de, emisor["fe_ruc"], emisor["fe_dv"], est, punto, numero,
                      emisor["fe_tipo_contribuyente"], fecha_emision,
                      emisor["fe_tipo_emision"], codigo_seguridad)
    total = round(sum(it["cantidad"] * it["precio_unitario"] for it in items), 2)
    de = {"tipo_de": tipo_de, "establecimiento": est, "punto": punto, "numero": numero,
          "timbrado": emisor["fe_timbrado"], "fecha_emision": fecha_emision,
          "ruc_receptor": ruc_receptor, "nombre_receptor": nombre_receptor,
          "cdc": cdc, "codigo_seguridad": codigo_seguridad}
    xml = _xml(emisor, de, items)

    try:
        cur = con.execute(
            "INSERT INTO documento_electronico (tipo_de, cartera_documento_id, establecimiento, "
            "punto, numero, timbrado, fecha_emision, ruc_receptor, nombre_receptor, total, "
            "codigo_seguridad, cdc, xml) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (tipo_de, cartera_documento_id, est, punto, numero, emisor["fe_timbrado"],
             fecha_emision, ruc_receptor, nombre_receptor, total, codigo_seguridad, cdc, xml),
        )
    except sqlite3.IntegrityError as ex:
        raise ErrorFE(f"No se pudo registrar el DE: {ex}") from ex
    auditar(con, "emitir", "documento_electronico", cur.lastrowid, cdc, usuario)
    con.commit()
    return cur.lastrowid


def emitir_desde_documento(con: sqlite3.Connection, cartera_documento_id: int, *,
                           items: list[dict] | None = None, tipo_de: str = "01",
                           usuario: str = "sistema") -> int:
    d = con.execute(
        "SELECT dd.*, t.nombre AS tercero_nombre, t.nif AS tercero_nif "
        "FROM documento dd JOIN tercero t ON t.id = dd.tercero_id WHERE dd.id = ?",
        (cartera_documento_id,),
    ).fetchone()
    if d is None:
        raise ErrorFE(f"Documento de cartera {cartera_documento_id} no existe")
    if d["sentido"] != "COBRAR":
        raise ErrorFE("Solo se emiten DE de documentos por cobrar (ventas)")
    if items is None:
        items = [{"descripcion": f"Venta según documento {d['numero']}",
                  "cantidad": 1, "precio_unitario": float(d["importe"]),
                  "iva": config.get_float(con, "py_iva_general", 0.10)}]
    return emitir(con, items=items, tipo_de=tipo_de, fecha_emision=d["fecha"],
                  ruc_receptor=d["tercero_nif"], nombre_receptor=d["tercero_nombre"],
                  cartera_documento_id=cartera_documento_id, usuario=usuario)


# --------------------------------------------------------------- transmisión
class Transmisor:
    def enviar(self, de: sqlite3.Row) -> dict:
        raise NotImplementedError


class TransmisorSimulado(Transmisor):
    """Aprueba localmente. Solo para desarrollo/pruebas."""

    def enviar(self, de: sqlite3.Row) -> dict:
        return {"estado": "APROBADO",
                "protocolo": f"SIM-{de['cdc'][-10:]}",
                "mensaje": "Aprobado por transmisor simulado (sin envío real a la SET)"}


def transmitir(con: sqlite3.Connection, de_id: int, transmisor: Transmisor | None = None,
               usuario: str = "sistema") -> dict:
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    if de is None:
        raise ErrorFE(f"DE {de_id} no existe")
    if de["estado"] not in ("GENERADO", "FIRMADO", "RECHAZADO"):
        raise ErrorFE(f"El DE está en estado {de['estado']}, no se puede transmitir")
    resp = (transmisor or TransmisorSimulado()).enviar(de)
    estado = "APROBADO" if resp.get("estado") == "APROBADO" else "RECHAZADO"
    import json
    con.execute("UPDATE documento_electronico SET estado = ?, respuesta = ? WHERE id = ?",
                (estado, json.dumps(resp, ensure_ascii=False), de_id))
    auditar(con, "transmitir", "documento_electronico", de_id, estado, usuario)
    con.commit()
    return {"de_id": de_id, "estado": estado, "respuesta": resp}


def cancelar(con: sqlite3.Connection, de_id: int, motivo: str, usuario: str = "sistema") -> None:
    de = con.execute("SELECT estado FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    if de is None:
        raise ErrorFE(f"DE {de_id} no existe")
    if de["estado"] != "APROBADO":
        raise ErrorFE("Solo se cancela un DE aprobado")
    con.execute("UPDATE documento_electronico SET estado = 'CANCELADO', respuesta = ? WHERE id = ?",
                (f"Cancelado: {motivo}", de_id))
    auditar(con, "cancelar", "documento_electronico", de_id, motivo, usuario)
    con.commit()


# --------------------------------------------------------------- consulta
def kude(con: sqlite3.Connection, de_id: int) -> dict:
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    if de is None:
        raise ErrorFE(f"DE {de_id} no existe")
    emisor = emisor_config(con)
    return {
        "cdc": de["cdc"],
        "tipo": TIPOS_DE.get(de["tipo_de"], de["tipo_de"]),
        "numero": f"{de['establecimiento']}-{de['punto']}-{de['numero']}",
        "timbrado": de["timbrado"],
        "fecha_emision": de["fecha_emision"],
        "emisor": {"ruc": f"{emisor['fe_ruc']}-{emisor['fe_dv']}",
                   "razon_social": emisor["fe_razon_social"]},
        "receptor": {"ruc": de["ruc_receptor"], "nombre": de["nombre_receptor"]},
        "total": de["total"],
        "estado": de["estado"],
        "ambiente": emisor["fe_ambiente"],
        "consulta_publica": f"https://ekuatia.set.gov.py/consultas/qr?nVersion=150&Id={de['cdc']}",
    }


def listar(con: sqlite3.Connection, estado: str | None = None) -> list[dict]:
    sql = "SELECT id, tipo_de, establecimiento, punto, numero, cdc, total, estado, fecha_emision FROM documento_electronico"
    params: list = []
    if estado:
        sql += " WHERE estado = ?"
        params.append(estado)
    sql += " ORDER BY id DESC"
    return [dict(r) for r in con.execute(sql, params)]
