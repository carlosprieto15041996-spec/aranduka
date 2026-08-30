"""Documentación para la SET (Marangatú): libro de ventas, libro de compras,
formulario 120 y el **archivo de importación** del registro de comprobantes.

El archivo sigue el formato de texto delimitado por barra vertical `|` de la
RG 90/2021 (una línea por comprobante, sin encabezado, importes en guaraníes
enteros, fechas dd/mm/aaaa, RUC sin dígito verificador). El orden exacto de los
campos está en `CAMPOS_VENTAS` / `CAMPOS_COMPRAS`: si la SET cambia el layout,
solo hay que reordenar esa lista.

Las notas de crédito y débito van como comprobantes propios (tipo 3 / 4) con
**importes positivos** — es la liquidación del formulario 120 la que resta las NC.
"""
from __future__ import annotations

import calendar
import io
import sqlite3
import zipfile
from datetime import date

from .ruc import digito_verificador

# tipo de comprobante (SET)
TIPO_COMPROBANTE = {"FAC": 1, "NC": 3, "ND": 4}
# tipo de identificación del cliente/proveedor
TIPO_ID_RUC = 1
TIPO_ID_CI = 2
TIPO_ID_INNOMINADO = 5
# condición de la operación
COND = {"CONTADO": 1, "CREDITO": 2}

# orden de los campos del archivo (RG 90/2021). Ajustar aquí si la SET cambia.
CAMPOS_VENTAS = [
    "tipo_registro", "tipo_identificacion", "identificacion", "nombre",
    "fecha", "tipo_comprobante", "timbrado", "numero_comprobante",
    "gravado_10", "iva_10", "gravado_5", "iva_5", "exento", "total",
]
CAMPOS_COMPRAS = CAMPOS_VENTAS + ["condicion"]


class ErrorMarangatu(Exception):
    pass


def _rango(periodo: str) -> tuple[str, str]:
    try:
        anio, mes = int(periodo[:4]), int(periodo[5:7])
        ult = calendar.monthrange(anio, mes)[1]
    except (ValueError, IndexError):
        raise ErrorMarangatu(f"Período inválido: {periodo} (use AAAA-MM)")
    return f"{anio:04d}-{mes:02d}-01", f"{anio:04d}-{mes:02d}-{ult:02d}"


def _g(x) -> int:
    return int(round(x or 0))


def _fecha_set(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[0:4]}"


def _id_tercero(nif: str | None) -> tuple[int, str, str]:
    """(tipo_identificacion, identificacion_sin_dv, dv)."""
    nif = (nif or "").strip()
    if not nif:
        return TIPO_ID_INNOMINADO, "0", ""
    num, _, dv = nif.partition("-")
    num = num.strip()
    if dv:
        return TIPO_ID_RUC, num, dv.strip()
    # sin guion: si tiene 5+ dígitos lo tratamos como RUC, si no como CI
    return (TIPO_ID_RUC if len(num) >= 6 else TIPO_ID_CI), num, ""


# --------------------------------------------------------------- comprobantes
def _comprobantes(con, tipo, periodo):
    d, h = _rango(periodo)
    filas = []
    for f in con.execute(
        "SELECT f.fecha, f.numero, f.timbrado, f.condicion, f.gravado_10, f.iva_10, "
        "f.gravado_5, f.iva_5, f.exento, f.total, t.nombre, t.nif "
        "FROM factura f JOIN tercero t ON t.id = f.tercero_id "
        "WHERE f.tipo = ? AND f.estado = 'REGISTRADA' AND f.fecha BETWEEN ? AND ? "
        "ORDER BY f.fecha, f.numero, f.id", (tipo, d, h),
    ):
        filas.append({**dict(f), "clase": "FAC", "signo": 1})
    for n in con.execute(
        "SELECT n.clase, n.fecha, n.numero, n.timbrado, n.gravado_10, n.iva_10, "
        "n.gravado_5, n.iva_5, n.exento, n.total, t.nombre, t.nif "
        "FROM nota n JOIN tercero t ON t.id = n.tercero_id "
        "WHERE n.tipo = ? AND n.estado = 'REGISTRADA' AND n.fecha BETWEEN ? AND ? "
        "ORDER BY n.fecha, n.numero, n.id", (tipo, d, h),
    ):
        filas.append({**dict(n), "condicion": "CONTADO",
                      "signo": -1 if n["clase"] == "NC" else 1})
    filas.sort(key=lambda x: (x["fecha"], x["numero"]))
    return filas


def _libro(con, tipo, periodo):
    d, h = _rango(periodo)
    filas = []
    neto = dict.fromkeys(("gravado_10", "iva_10", "gravado_5", "iva_5", "exento", "total"), 0.0)
    for c in _comprobantes(con, tipo, periodo):
        tid, ident, dv = _id_tercero(c["nif"])
        fila = {
            "fecha": c["fecha"], "doc": c["clase"], "signo": c["signo"],
            "tipo_comprobante": TIPO_COMPROBANTE.get(c["clase"], 1),
            "timbrado": (c["timbrado"] or ""), "numero_comprobante": c["numero"],
            "tipo_identificacion": tid, "identificacion": ident, "dv": dv,
            "nombre": c["nombre"] or "SIN NOMBRE",
            "condicion": COND.get((c.get("condicion") or "CONTADO").upper(), 1),
            # importes SIEMPRE positivos (la NC lleva su tipo 3)
            "gravado_10": _g(c["gravado_10"]), "iva_10": _g(c["iva_10"]),
            "gravado_5": _g(c["gravado_5"]), "iva_5": _g(c["iva_5"]),
            "exento": _g(c["exento"]), "total": _g(c["total"]),
        }
        filas.append(fila)
        for k in neto:
            neto[k] += c["signo"] * c[k]
    neto = {k: round(v, 2) for k, v in neto.items()}
    return {"periodo": periodo, "desde": d, "hasta": h, "filas": filas, "totales": neto}


def libro_ventas(con: sqlite3.Connection, periodo: str) -> dict:
    return _libro(con, "VENTA", periodo)


def libro_compras(con: sqlite3.Connection, periodo: str) -> dict:
    return _libro(con, "COMPRA", periodo)


# --------------------------------------------------------------- formulario 120
def formulario_120(con: sqlite3.Connection, periodo: str,
                   saldo_favor_anterior: float = 0.0) -> dict:
    from . import retenciones as _ret
    v = libro_ventas(con, periodo)["totales"]
    c = libro_compras(con, periodo)["totales"]
    debito = round(v["iva_10"] + v["iva_5"], 2)
    credito = round(c["iva_10"] + c["iva_5"], 2)
    ret_sufrida_iva = _ret.libro(con, periodo, "SUFRIDA")["totales"]["iva"]
    ret_practicada_iva = _ret.libro(con, periodo, "PRACTICADA")["totales"]["iva"]
    saldo = round(debito - credito - ret_sufrida_iva - saldo_favor_anterior, 2)
    return {
        "periodo": periodo,
        "retenciones_iva_sufridas": round(ret_sufrida_iva, 2),
        "retenciones_iva_practicadas": round(ret_practicada_iva, 2),
        "ventas_gravadas_10": round(v["gravado_10"], 2), "debito_10": round(v["iva_10"], 2),
        "ventas_gravadas_5": round(v["gravado_5"], 2), "debito_5": round(v["iva_5"], 2),
        "ventas_exentas": round(v["exento"], 2),
        "total_debito_fiscal": debito,
        "compras_gravadas_10": round(c["gravado_10"], 2), "credito_10": round(c["iva_10"], 2),
        "compras_gravadas_5": round(c["gravado_5"], 2), "credito_5": round(c["iva_5"], 2),
        "compras_exentas": round(c["exento"], 2),
        "total_credito_fiscal": credito,
        "saldo_favor_anterior": round(saldo_favor_anterior, 2),
        "iva_a_pagar": max(0.0, saldo),
        "saldo_a_favor": abs(min(0.0, saldo)),
        "resultado": "A PAGAR" if saldo > 0.005 else ("SALDO A FAVOR" if saldo < -0.005 else "SIN SALDO"),
    }


# --------------------------------------------------------------- validación
import re

_RE_NUM_COMP = re.compile(r"^\d{3}-\d{3}-\d{7}$")


def validar(con: sqlite3.Connection, periodo: str) -> dict:
    """Revisa que cada comprobante cumpla las reglas de la SET antes de generar el archivo."""
    problemas = []
    d, h = _rango(periodo)
    vistos: dict = {}
    for tipo in ("VENTA", "COMPRA"):
        for c in _comprobantes(con, tipo, periodo):
            ref = f"{tipo} {c['clase']} {c['numero']}"
            nif = (c["nif"] or "").strip()
            if tipo == "COMPRA" and not nif:
                problemas.append({"comprobante": ref, "problema": "el proveedor no tiene RUC"})
            if nif and "-" in nif:
                num, _, dv = nif.partition("-")
                if not dv.isdigit() or digito_verificador(num) != int(dv):
                    problemas.append({"comprobante": ref, "problema": f"RUC con DV incorrecto: {nif}"})
            if not _RE_NUM_COMP.match(str(c["numero"] or "")):
                problemas.append({"comprobante": ref,
                                  "problema": f"número no tiene formato 000-000-0000000: {c['numero']}"})
            if not (c["timbrado"] and str(c["timbrado"]).isdigit() and len(str(c["timbrado"])) == 8):
                problemas.append({"comprobante": ref,
                                  "problema": f"timbrado inválido (8 dígitos): {c['timbrado']!r}"})
            if not (d <= c["fecha"] <= h):
                problemas.append({"comprobante": ref, "problema": f"fecha fuera del período: {c['fecha']}"})
            suma = round(c["gravado_10"] + c["iva_10"] + c["gravado_5"] + c["iva_5"] + c["exento"], 2)
            if abs(suma - round(c["total"], 2)) > 0.5:
                problemas.append({"comprobante": ref,
                                  "problema": f"la suma de columnas ({suma}) no da el total ({c['total']})"})
            iva10_ok = abs(c["iva_10"] - c["gravado_10"] * 0.10) <= max(1.0, c["gravado_10"] * 0.001)
            if c["gravado_10"] and not iva10_ok:
                problemas.append({"comprobante": ref, "problema": "el IVA 10% no coincide con la base"})
            k = (tipo, c["clase"], c["numero"])
            if k in vistos:
                problemas.append({"comprobante": ref, "problema": "comprobante duplicado"})
            vistos[k] = True
    return {"periodo": periodo, "ok": not problemas, "errores": problemas}


# --------------------------------------------------------------- archivo SET
def _linea(fila: dict, campos: list[str]) -> str:
    m = {
        "tipo_registro": "1",
        "tipo_identificacion": fila["tipo_identificacion"],
        "identificacion": fila["identificacion"],
        "nombre": (fila["nombre"] or "SIN NOMBRE").upper().replace("|", " ")[:60],
        "fecha": _fecha_set(fila["fecha"]),
        "tipo_comprobante": fila["tipo_comprobante"],
        "timbrado": fila["timbrado"],
        "numero_comprobante": fila["numero_comprobante"],
        "gravado_10": fila["gravado_10"], "iva_10": fila["iva_10"],
        "gravado_5": fila["gravado_5"], "iva_5": fila["iva_5"],
        "exento": fila["exento"], "total": fila["total"],
        "condicion": fila["condicion"],
    }
    return "|".join(str(m[c]) for c in campos)


def archivo_ventas(con: sqlite3.Connection, periodo: str) -> str:
    lib = libro_ventas(con, periodo)
    return "\r\n".join(_linea(f, CAMPOS_VENTAS) for f in lib["filas"])


def archivo_compras(con: sqlite3.Connection, periodo: str) -> str:
    lib = libro_compras(con, periodo)
    return "\r\n".join(_linea(f, CAMPOS_COMPRAS) for f in lib["filas"])


def paquete_marangatu(con: sqlite3.Connection, periodo: str) -> bytes:
    """ZIP con ventas_AAAAMM.txt, compras_AAAAMM.txt y validacion.txt."""
    val = validar(con, periodo)
    sello = periodo.replace("-", "")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"ventas_{sello}.txt", archivo_ventas(con, periodo))
        z.writestr(f"compras_{sello}.txt", archivo_compras(con, periodo))
        if val["ok"]:
            z.writestr("validacion.txt", "Sin observaciones. Los archivos están listos para presentar.")
        else:
            z.writestr("validacion.txt", "OBSERVACIONES A CORREGIR:\r\n" +
                       "\r\n".join(f"- {e['comprobante']}: {e['problema']}" for e in val["errores"]))
    return buf.getvalue()


# --------------------------------------------------------------- declaración
def declaracion_mensual(con: sqlite3.Connection, periodo: str,
                        saldo_favor_anterior: float = 0.0) -> dict:
    ventas = libro_ventas(con, periodo)
    compras = libro_compras(con, periodo)
    return {
        "periodo": periodo,
        "empresa": _empresa(con),
        "libro_ventas": ventas,
        "libro_compras": compras,
        "formulario_120": formulario_120(con, periodo, saldo_favor_anterior),
        "validacion": validar(con, periodo),
        "comprobantes": {"ventas": len(ventas["filas"]), "compras": len(compras["filas"])},
    }


def _empresa(con):
    from . import config
    return {"ruc": f"{config.get(con, 'fe_ruc', '')}-{config.get(con, 'fe_dv', '')}",
            "razon_social": config.get(con, "fe_razon_social", "")}
