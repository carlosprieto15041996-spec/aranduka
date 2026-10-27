"""Archivos para el **Software Cliente Hechauka** de la DNIT (ex SET).

⚠️ **DISCONTINUADO.** La RG 90/2021 creó el Registro Electrónico de Comprobantes
de Marangatú "en reemplazo de Hechauka" y derogó la RG 48/2014 desde el
1-ene-2022 (salvo el Régimen de Turismo). Este módulo ya no se expone en la API
(`api/main.py`); queda solo por si algún "agente de información" residual todavía
lo necesita. Para el cumplimiento del IVA hoy: `contabilidad/marangatu.py`.


Hechauka es el sistema integrado de recopilación de información: los *agentes
de información* (entes públicos, autárquicos, descentralizados, grandes
contribuyentes y demás obligados) presentan sus libros de compras y ventas
en archivos que genera —o importa— el programa cliente Hechauka.

Formularios cubiertos aquí:
  - **211** Libro de Compras (código de obligación 911), versión 2
  - **221** Libro de Ventas  (código de obligación 921), versión 2

Formato (Especificaciones Técnicas Hechauka v3.2.1):
  - texto **delimitado por tabuladores**, extensión `.txt`
  - primero un registro de **encabezado** (Tipo Registro = 1), luego los
    registros de **detalle** (Tipo Registro = 2)
  - importes en guaraníes **enteros, sin céntimos, sin puntos ni comas**
  - fechas `DD/MM/AAAA`; RUC sin guiones ni el dígito verificador
  - sin movimiento en el período → sólo el encabezado con cantidad 0 y monto 0

Los RUC genéricos de la DNIT se usan cuando el tercero no tiene RUC:
  - ventas a consumidor final / no contribuyentes → 44444401 DV 7 (consolidado
    una sola vez por período: tipo de documento, número y timbrado en 0)
  - compras del exterior → 99999901 DV 0
"""
from __future__ import annotations

import io
import sqlite3
import zipfile

from . import config
from .marangatu import _comprobantes, _rango, _g, _fecha_set, ErrorMarangatu
from .ruc import digito_verificador

TAB = "\t"

# tipo de documento según Hechauka (¡ojo! ND = 2, distinto de Marangatú RG 90)
TIPO_DOC_COMPRA = {"FAC": 1, "ND": 2, "NC": 3}
TIPO_DOC_VENTA = {"FAC": 1, "ND": 2, "NC": 3}

# tipo de operación (imputación del crédito) — 8 = compras del período y
# crédito fiscal por operaciones gravadas (caso habitual)
TIPO_OPERACION_COMPRA = 8

RUC_CONSUMIDOR_FINAL = ("44444401", "7")
RUC_PROVEEDOR_EXTERIOR = ("99999901", "0")


class ErrorHechauka(ErrorMarangatu):
    pass


def _ruc_dv(nif: str | None, generico: tuple[str, str]) -> tuple[str, str]:
    """(ruc_sin_dv, dv). Si no hay RUC devuelve el genérico indicado."""
    nif = (nif or "").strip()
    if not nif:
        return generico
    num, _, dv = nif.partition("-")
    num = num.strip()
    dv = dv.strip()
    if not dv:
        dv = str(digito_verificador(num)) if num.isdigit() else "0"
    return num, dv


def _periodo_aaaamm(periodo: str) -> str:
    return periodo[:4] + periodo[5:7]


def _num_doc(numero: str, clase: str) -> str:
    n = (numero or "").strip()
    return n or "0"


def _agente(con) -> dict:
    ruc = config.get(con, "fe_ruc", "") or ""
    dv = config.get(con, "fe_dv", "") or (str(digito_verificador(ruc)) if ruc.isdigit() else "0")
    nombre = (config.get(con, "fe_razon_social", "") or "").upper().replace(TAB, " ")[:80]
    persona_fisica = (config.get(con, "fe_tipo_contribuyente", "1") or "1") == "1"
    return {"ruc": ruc, "dv": dv, "nombre": nombre or "SIN NOMBRE",
            "rl_ruc": "0", "rl_dv": "0", "rl_nombre": "0" if persona_fisica else ""}


# --------------------------------------------------------------- compras (211)
def _detalle_compras(con, periodo):
    filas = []
    for c in _comprobantes(con, "COMPRA", periodo):
        ruc, dv = _ruc_dv(c["nif"], RUC_PROVEEDOR_EXTERIOR)
        cond = 1 if (c.get("condicion") or "CONTADO").upper() == "CONTADO" else 2
        filas.append({
            "ruc": ruc, "dv": dv,
            "nombre": (c["nombre"] or "SIN NOMBRE").upper().replace(TAB, " ")[:80],
            "timbrado": (c["timbrado"] or "0"),
            "tipo_doc": TIPO_DOC_COMPRA.get(c["clase"], 1),
            "numero": _num_doc(c["numero"], c["clase"]),
            "fecha": _fecha_set(c["fecha"]),
            "grav_10": _g(c["gravado_10"]), "iva_10": _g(c["iva_10"]),
            "grav_5": _g(c["gravado_5"]), "iva_5": _g(c["iva_5"]),
            "exento": _g(c["exento"]),
            "tipo_op": TIPO_OPERACION_COMPRA,
            "cond": cond, "cuotas": 0 if cond == 1 else 1,
        })
    return filas


def libro_compras(con: sqlite3.Connection, periodo: str, *, rectificativa: bool = False) -> dict:
    _rango(periodo)
    ag = _agente(con)
    filas = _detalle_compras(con, periodo)
    monto_total = sum(f["grav_10"] + f["grav_5"] + f["exento"] for f in filas)  # sin IVA
    encabezado = [
        1, _periodo_aaaamm(periodo), 2 if rectificativa else 1, 911, 211,
        ag["ruc"], ag["dv"], ag["nombre"], ag["rl_ruc"], ag["rl_dv"], ag["rl_nombre"],
        len(filas), monto_total, "NO", 2,
    ]
    return {"periodo": periodo, "formulario": 211, "encabezado": encabezado,
            "filas": filas, "cantidad": len(filas), "monto_total": monto_total}


def archivo_compras(con: sqlite3.Connection, periodo: str, *, rectificativa: bool = False) -> str:
    lib = libro_compras(con, periodo, rectificativa=rectificativa)
    lineas = [TAB.join(str(x) for x in lib["encabezado"])]
    for f in lib["filas"]:
        lineas.append(TAB.join(str(x) for x in [
            2, f["ruc"], f["dv"], f["nombre"], f["timbrado"], f["tipo_doc"], f["numero"],
            f["fecha"], f["grav_10"], f["iva_10"], f["grav_5"], f["iva_5"], f["exento"],
            f["tipo_op"], f["cond"], f["cuotas"],
        ]))
    return "\r\n".join(lineas)


# --------------------------------------------------------------- ventas (221)
def _detalle_ventas(con, periodo):
    filas, consolidado = [], None
    _, hasta = _rango(periodo)
    for c in _comprobantes(con, "VENTA", periodo):
        nif = (c["nif"] or "").strip()
        v10, i10 = _g(c["gravado_10"]), _g(c["iva_10"])
        v5, i5 = _g(c["gravado_5"]), _g(c["iva_5"])
        ex = _g(c["exento"])
        if not nif:
            # consumidor final: una sola línea consolidada por período
            if consolidado is None:
                consolidado = {
                    "ruc": RUC_CONSUMIDOR_FINAL[0], "dv": RUC_CONSUMIDOR_FINAL[1],
                    "nombre": "CONSUMIDOR FINAL", "tipo_doc": 0, "numero": "0",
                    "fecha": _fecha_set(hasta), "timbrado": "0",
                    "v10": 0, "i10": 0, "v5": 0, "i5": 0, "ex": 0, "cond": 1, "cuotas": 0,
                }
            # una NC a consumidor final RESTA del consolidado (antes sumaba)
            sg = c.get("signo", 1)
            consolidado["v10"] += sg * v10; consolidado["i10"] += sg * i10
            consolidado["v5"] += sg * v5; consolidado["i5"] += sg * i5
            consolidado["ex"] += sg * ex
            continue
        ruc, dv = _ruc_dv(nif, RUC_CONSUMIDOR_FINAL)
        cond = 1 if (c.get("condicion") or "CONTADO").upper() == "CONTADO" else 2
        filas.append({
            "ruc": ruc, "dv": dv,
            "nombre": (c["nombre"] or "SIN NOMBRE").upper().replace(TAB, " ")[:80],
            "tipo_doc": TIPO_DOC_VENTA.get(c["clase"], 1),
            "numero": _num_doc(c["numero"], c["clase"]),
            "fecha": _fecha_set(c["fecha"]),
            "v10": v10, "i10": i10, "v5": v5, "i5": i5, "ex": ex,
            "cond": cond, "cuotas": 0 if cond == 1 else 1,
            "timbrado": (c["timbrado"] or "0"),
        })
    if consolidado is not None:
        filas.append(consolidado)
    return filas


def libro_ventas(con: sqlite3.Connection, periodo: str, *, rectificativa: bool = False) -> dict:
    _rango(periodo)
    ag = _agente(con)
    filas = _detalle_ventas(con, periodo)
    monto_reportado = sum(f["v10"] + f["i10"] + f["v5"] + f["i5"] + f["ex"] for f in filas)
    encabezado = [
        1, _periodo_aaaamm(periodo), 2 if rectificativa else 1, 921, 221,
        ag["ruc"], ag["dv"], ag["nombre"], ag["rl_ruc"], ag["rl_dv"], ag["rl_nombre"],
        len(filas), monto_reportado, 2,
    ]
    return {"periodo": periodo, "formulario": 221, "encabezado": encabezado,
            "filas": filas, "cantidad": len(filas), "monto_total": monto_reportado}


def archivo_ventas(con: sqlite3.Connection, periodo: str, *, rectificativa: bool = False) -> str:
    lib = libro_ventas(con, periodo, rectificativa=rectificativa)
    lineas = [TAB.join(str(x) for x in lib["encabezado"])]
    for f in lib["filas"]:
        ingreso = f["v10"] + f["i10"] + f["v5"] + f["i5"] + f["ex"]
        lineas.append(TAB.join(str(x) for x in [
            2, f["ruc"], f["dv"], f["nombre"], f["tipo_doc"], f["numero"], f["fecha"],
            f["v10"], f["i10"], f["v5"], f["i5"], f["ex"], ingreso,
            f["cond"], f["cuotas"], f["timbrado"],
        ]))
    return "\r\n".join(lineas)


# --------------------------------------------------------------- paquete
def paquete_hechauka(con: sqlite3.Connection, periodo: str) -> bytes:
    """ZIP con `hechauka_211_compras_AAAAMM.txt` y `hechauka_221_ventas_AAAAMM.txt`."""
    sello = _periodo_aaaamm(periodo)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"hechauka_211_compras_{sello}.txt", archivo_compras(con, periodo))
        z.writestr(f"hechauka_221_ventas_{sello}.txt", archivo_ventas(con, periodo))
    return buf.getvalue()
