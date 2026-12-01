"""Reporte "Consulta de Comprobantes Electrónicos" de Marangatú → conciliación.

El contador descarga de Marangatú (Consultas › Comprobantes Electrónicos /
Virtuales) un CSV con todo lo que la SET tiene a nombre del RUC: lo que la
empresa emitió por SIFEN y lo que le facturaron. Acá se lee ese CSV y se lo
cruza con lo registrado en Aranduka, para ver antes de presentar el IVA (y el
registro de comprobantes, obligación 955):

  - lo que la SET tiene y Aranduka no (una compra que nunca se cargó: crédito
    fiscal perdido; una venta que no está en el libro: débito sin declarar);
  - lo que Aranduka tiene como electrónico y la SET no;
  - diferencias de importe, timbrado o fecha;
  - comprobantes que en SIFEN figuran cancelados/rechazados y que en Aranduka
    siguen registrados.

Formato del CSV (muestra y manual que pasó el contador, dic-2026): separador
";", una fila de encabezado, fechas DD/MM/AAAA, la base gravada SIN IVA con el
IVA en su propia columna (al revés que el TXT de la RG 90/2021, donde va con
IVA incluido). Se leen las columnas por NOMBRE de encabezado, no por posición,
por si la SET agrega o reordena columnas. Solo cuenta lo que está "Aprobado".

Las compras que falten se pueden cargar desde acá (`registrar_compras`) con una
línea por tasa de IVA: el CSV no trae el detalle de ítems. Si el XML del
documento ya se importó en "Facturas electrónicas recibidas", conviene
registrarla desde ahí (trae los ítems).
"""
from __future__ import annotations

import csv
import io
import re
import sqlite3
import unicodedata
from datetime import date

from . import config
from .db import auditar
from .facturacion_electronica import validar_cdc


class ErrorConsulta(Exception):
    pass


# encabezado normalizado -> clave interna. Varios alias por si la SET cambia
# el nombre (el manual dice "GRAV_5" en una tabla y "GRAVADA_5" en el ejemplo).
_COLUMNAS = {
    "TIPO_COMPROBANTE": "tipo_texto",
    "CODIGO_TIPO_COMPROBANTE": "codigo_tipo", "CODIGO": "codigo_tipo",
    "TIMBRADO": "timbrado",
    "NUMERO_COMPROBANTE": "numero", "NUMERO": "numero",
    "FECHA_EMISION": "fecha",
    "RUC_EMISOR": "ruc_emisor", "DV_EMISOR": "dv_emisor",
    "RAZON_SOCIAL_EMISOR": "nombre_emisor",
    "RUC_RECEPTOR": "ruc_receptor", "DV_RECEPTOR": "dv_receptor",
    "RAZON_SOCIAL_RECEPTOR": "nombre_receptor",
    "CONDICION_VENTA": "condicion", "CONDICION": "condicion",
    "MONEDA": "moneda", "TIPO_CAMBIO": "tipo_cambio",
    "GRAVADA_10": "gravado_10", "GRAV_10": "gravado_10", "IVA_10": "iva_10",
    "GRAVADA_5": "gravado_5", "GRAV_5": "gravado_5", "IVA_5": "iva_5",
    "EXENTA": "exento", "EXENTO": "exento",
    "TOTAL_COMPROBANTE": "total", "TOTAL": "total",
    "CDC": "cdc", "ESTADO_SIFEN": "estado", "ESTADO": "estado",
}
_OBLIGATORIAS = ("numero", "fecha", "ruc_emisor", "ruc_receptor", "total", "estado")
_MONTOS = ("gravado_10", "iva_10", "gravado_5", "iva_5", "exento", "total")
_MAX_FILAS = 20_000
# receptor innominado en SIFEN (consumidor final sin documento)
_INNOMINADOS = {"", "0", "44444401"}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").strip()).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]+", "_", s.upper()).strip("_")


def _monto(s: str) -> float:
    """'10000000', '10.000.000', '1.234,50', '1234.50' -> float."""
    s = (s or "").strip().replace(" ", "")
    if not s:
        return 0.0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    return float(s)


def _fecha(s: str) -> str:
    s = (s or "").strip()[:10]
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        return date(int(m[3]), int(m[2]), int(m[1])).isoformat()
    return date.fromisoformat(s).isoformat()   # por si viene AAAA-MM-DD


def _clase(tipo_texto: str, codigo: str) -> str:
    t = _norm(tipo_texto)
    if "CREDITO" in t or codigo == "110":
        return "NC"
    if "DEBITO" in t or codigo == "111":
        return "ND"
    if "AUTOFACTURA" in t:
        return "AUTOFACTURA"
    if "FACTURA" in t or codigo in ("101", "109", "1"):
        return "FAC"
    return "OTRO"


def _ruc(s: str) -> str:
    """RUC sin DV ni ceros a la izquierda (el CSV y el tercero.nif pueden diferir)."""
    return (s or "").strip().partition("-")[0].strip().lstrip("0")


def leer_csv(texto: str) -> dict:
    """{'filas': [...], 'errores': [{'linea', 'problema'}]}. Lanza ErrorConsulta
    si el archivo no tiene la forma del reporte."""
    texto = (texto or "").lstrip("﻿")
    if not texto.strip():
        raise ErrorConsulta("El archivo está vacío")
    primera = texto.splitlines()[0]
    delim = ";" if ";" in primera else ("\t" if "\t" in primera else ",")
    lector = csv.reader(io.StringIO(texto), delimiter=delim)
    encabezado = next(lector)
    claves = [_COLUMNAS.get(_norm(h)) for h in encabezado]
    faltan = [c for c in _OBLIGATORIAS if c not in claves]
    if faltan:
        raise ErrorConsulta(
            "No parece el reporte de Consulta de Comprobantes de Marangatú: faltan las "
            "columnas " + ", ".join(c.upper() for c in faltan))
    filas, errores = [], []
    for n, valores in enumerate(lector, start=2):
        if not any(v.strip() for v in valores):
            continue
        if len(filas) >= _MAX_FILAS:
            raise ErrorConsulta(f"El archivo tiene más de {_MAX_FILAS} filas: dividilo por mes")
        crudo = {k: v.strip() for k, v in zip(claves, valores) if k}
        try:
            f = {
                "linea": n,
                "tipo_texto": crudo.get("tipo_texto", ""),
                "codigo_tipo": crudo.get("codigo_tipo", ""),
                "timbrado": crudo.get("timbrado", ""),
                "numero": crudo["numero"],
                "fecha": _fecha(crudo["fecha"]),
                "ruc_emisor": _ruc(crudo["ruc_emisor"]),
                "dv_emisor": crudo.get("dv_emisor", ""),
                "nombre_emisor": crudo.get("nombre_emisor", ""),
                "ruc_receptor": _ruc(crudo["ruc_receptor"]),
                "dv_receptor": crudo.get("dv_receptor", ""),
                "nombre_receptor": crudo.get("nombre_receptor", ""),
                "condicion": "CREDITO" if "CRED" in _norm(crudo.get("condicion", "")) else "CONTADO",
                "moneda": (crudo.get("moneda") or "PYG").upper(),
                "tipo_cambio": _monto(crudo.get("tipo_cambio") or "1") or 1.0,
                "cdc": re.sub(r"\D", "", crudo.get("cdc", "")),
                "estado": crudo["estado"],
                **{k: _monto(crudo.get(k, "")) for k in _MONTOS},
            }
        except (KeyError, ValueError) as e:
            errores.append({"linea": n, "problema": f"fila ilegible ({e})"})
            continue
        f["clase"] = _clase(f["tipo_texto"], f["codigo_tipo"])
        f["aprobado"] = _norm(f["estado"]).startswith("APROBADO")
        if f["moneda"] != "PYG":   # Aranduka registra en guaraníes
            for k in _MONTOS:
                f[k] = round(f[k] * f["tipo_cambio"])
        suma = f["gravado_10"] + f["iva_10"] + f["gravado_5"] + f["iva_5"] + f["exento"]
        if abs(suma - f["total"]) > 1:
            errores.append({"linea": n, "problema":
                            f"{f['numero']}: gravada + IVA + exenta ({suma:,.0f}) no da el total "
                            f"({f['total']:,.0f})"})
        filas.append(f)
    return {"filas": filas, "errores": errores}


# ---------------------------------------------------------------- conciliación
def _registrados(con, desde: str, hasta: str) -> list[dict]:
    regs = []
    for r in con.execute(
        "SELECT f.id, 'FAC' AS clase, f.tipo, f.numero, f.timbrado, f.fecha, f.total, f.de_id, "
        "t.nif, t.nombre FROM factura f JOIN tercero t ON t.id = f.tercero_id "
        "WHERE f.estado = 'REGISTRADA' AND f.fecha BETWEEN ? AND ?", (desde, hasta)):
        regs.append({**dict(r), "tabla": "factura"})
    for r in con.execute(
        "SELECT n.id, n.clase, n.tipo, n.numero, n.timbrado, n.fecha, n.total, n.de_id, "
        "t.nif, t.nombre FROM nota n JOIN tercero t ON t.id = n.tercero_id "
        "WHERE n.estado = 'REGISTRADA' AND n.fecha BETWEEN ? AND ?", (desde, hasta)):
        regs.append({**dict(r), "tabla": "nota"})
    return regs


def _cdc_por_registro(con) -> dict:
    """(tabla, id) -> CDC, de lo emitido por Aranduka y de lo recibido por XML."""
    m = {}
    for r in con.execute("SELECT f.id, d.cdc FROM factura f JOIN documento_electronico d "
                         "ON d.id = f.de_id WHERE d.cdc IS NOT NULL"):
        m[("factura", r["id"])] = r["cdc"]
    for r in con.execute("SELECT n.id, d.cdc FROM nota n JOIN documento_electronico d "
                         "ON d.id = n.de_id WHERE d.cdc IS NOT NULL"):
        m[("nota", r["id"])] = r["cdc"]
    for r in con.execute("SELECT factura_id, cdc FROM de_recibido WHERE factura_id IS NOT NULL"):
        m[("factura", r["factura_id"])] = r["cdc"]
    for r in con.execute("SELECT id, cdc FROM factura WHERE cdc IS NOT NULL"):
        m[("factura", r["id"])] = r["cdc"]
    return m


def _resumen(f: dict, lado: str) -> dict:
    contra = f["receptor"] if lado == "VENTA" else f["emisor"]
    return {"lado": lado, "clase": f["clase"], "tipo": f["tipo_texto"], "numero": f["numero"],
            "timbrado": f["timbrado"], "fecha": f["fecha"], "ruc": contra["ruc"],
            "nombre": contra["nombre"], "total": f["total"], "cdc": f["cdc"],
            "estado": f["estado"]}


def conciliar(con: sqlite3.Connection, texto: str) -> dict:
    ruc = _ruc(config.get(con, "fe_ruc", "") or "")
    if not ruc:
        raise ErrorConsulta("Cargá el RUC de la empresa (Configuración › Facturación "
                            "electrónica) para saber qué es venta y qué es compra")
    leido = leer_csv(texto)
    filas = leido["filas"]
    out = {"ruc": ruc, "desde": None, "hasta": None, "filas": len(filas),
           "coinciden": [], "diferencias": [], "faltan_en_aranduka": [],
           "faltan_en_marangatu": [], "no_aprobados_registrados": [],
           "no_aprobados": 0, "ajenos": [], "errores": leido["errores"]}
    if not filas:
        return out
    desde = min(f["fecha"] for f in filas)
    hasta = max(f["fecha"] for f in filas)
    # lo registrado se toma por meses completos: el reporte se baja por mes
    desde_mes, hasta_mes = desde[:8] + "01", hasta[:8] + "31"
    out["desde"], out["hasta"] = desde, hasta
    regs = _registrados(con, desde_mes, hasta_mes)
    cdcs = _cdc_por_registro(con)
    por_cdc = {cdcs[(r["tabla"], r["id"])]: r for r in regs if (r["tabla"], r["id"]) in cdcs}
    por_num: dict[tuple, list] = {}
    for r in regs:
        por_num.setdefault((r["tipo"], r["clase"], r["numero"]), []).append(r)
    usados = set()

    for f in filas:
        f["emisor"] = {"ruc": f["ruc_emisor"], "nombre": f["nombre_emisor"]}
        f["receptor"] = {"ruc": f["ruc_receptor"], "nombre": f["nombre_receptor"]}
        if f["ruc_emisor"] == ruc and f["clase"] != "AUTOFACTURA":
            lado = "VENTA"
        elif f["ruc_receptor"] == ruc or (f["ruc_emisor"] == ruc and f["clase"] == "AUTOFACTURA"):
            lado = "COMPRA"
        else:
            out["ajenos"].append({"linea": f["linea"], "numero": f["numero"],
                                  "problema": "ni el emisor ni el receptor es esta empresa"})
            continue
        res = _resumen(f, lado)
        clase = "FAC" if f["clase"] in ("FAC", "AUTOFACTURA") else f["clase"]
        contra_ruc = res["ruc"] if f["clase"] != "AUTOFACTURA" else ""
        reg = por_cdc.get(f["cdc"]) if f["cdc"] else None
        if reg is None:
            candidatos = [r for r in por_num.get((lado, clase, f["numero"]), [])
                          if (r["tabla"], r["id"]) not in usados]
            if contra_ruc and contra_ruc not in _INNOMINADOS:
                candidatos = [r for r in candidatos if _ruc(r["nif"]) == contra_ruc] or \
                             [r for r in candidatos if not r["nif"]]
            reg = candidatos[0] if candidatos else None
        if reg is not None:
            usados.add((reg["tabla"], reg["id"]))
        if not f["aprobado"]:
            out["no_aprobados"] += 1
            if reg is not None:
                out["no_aprobados_registrados"].append(
                    {**res, "registro": {"tabla": reg["tabla"], "id": reg["id"]},
                     "problema": f"En SIFEN figura '{f['estado']}' pero en Aranduka está registrado: "
                                 "anulalo o revisalo"})
            continue
        if reg is None:
            out["faltan_en_aranduka"].append(res)
            continue
        dif = []
        if abs((reg["total"] or 0) - f["total"]) >= 1:
            dif.append(f"total {reg['total']:,.0f} en Aranduka vs {f['total']:,.0f} en Marangatú")
        if reg["timbrado"] and f["timbrado"] and str(reg["timbrado"]).strip() != f["timbrado"]:
            dif.append(f"timbrado {reg['timbrado']} vs {f['timbrado']}")
        if reg["fecha"] != f["fecha"]:
            dif.append(f"fecha {reg['fecha']} vs {f['fecha']}")
        destino = out["diferencias"] if dif else out["coinciden"]
        destino.append({**res, "registro": {"tabla": reg["tabla"], "id": reg["id"]},
                        **({"problema": "; ".join(dif)} if dif else {})})

    # al revés: lo que Aranduka sabe electrónico (emitido por SIFEN o importado
    # por XML) y la SET no lista. Lo de papel no aparece en este reporte: no se
    # marca como faltante.
    for r in regs:
        if (r["tabla"], r["id"]) in usados or r["fecha"] < desde_mes or r["fecha"] > hasta_mes:
            continue
        if (r["tabla"], r["id"]) in cdcs:
            out["faltan_en_marangatu"].append({
                "lado": r["tipo"], "clase": r["clase"], "numero": r["numero"],
                "timbrado": r["timbrado"], "fecha": r["fecha"], "nombre": r["nombre"],
                "total": r["total"], "cdc": cdcs[(r["tabla"], r["id"])],
                "registro": {"tabla": r["tabla"], "id": r["id"]}})
    for k in ("coinciden", "diferencias", "faltan_en_aranduka", "faltan_en_marangatu"):
        out[k].sort(key=lambda x: (x["lado"], x["fecha"], x["numero"]))
    out["resumen"] = {
        "coinciden": len(out["coinciden"]), "diferencias": len(out["diferencias"]),
        "compras_sin_cargar": sum(1 for x in out["faltan_en_aranduka"] if x["lado"] == "COMPRA"),
        "ventas_sin_cargar": sum(1 for x in out["faltan_en_aranduka"] if x["lado"] == "VENTA"),
        "faltan_en_marangatu": len(out["faltan_en_marangatu"]),
        "no_aprobados_registrados": len(out["no_aprobados_registrados"]),
    }
    return out


# ------------------------------------------------------- cargar compras faltantes
def registrar_compras(con: sqlite3.Connection, texto: str, claves: list[str], *,
                      cuenta: str | None = None, usuario: str = "sistema") -> dict:
    """Registra como compra las facturas del CSV elegidas (`claves`: CDC, o
    `numero|ruc` si la fila no trae CDC) que sigan faltando en Aranduka. Todas en
    una sola transacción: si una falla, no queda ninguna a medias."""
    from . import facturas, terceros
    from .facturas import Item
    rec = conciliar(con, texto)
    faltan = {(x["cdc"] or f"{x['numero']}|{x['ruc']}"): x
              for x in rec["faltan_en_aranduka"] if x["lado"] == "COMPRA"}
    leidas = {(f["cdc"] or f"{f['numero']}|{f['ruc_emisor']}"): f for f in leer_csv(texto)["filas"]}
    pedidas = list(dict.fromkeys(claves))
    if not pedidas:
        raise ErrorConsulta("No elegiste ningún comprobante")
    creadas, saltadas = [], []
    try:
        for k in pedidas:
            x = faltan.get(k)
            if x is None:
                saltadas.append({"clave": k, "motivo": "ya está registrada o no es una compra aprobada"})
                continue
            if x["clase"] != "FAC":
                saltadas.append({"clave": k, "numero": x["numero"], "motivo":
                                 "las notas de crédito/débito se cargan desde Cartera, contra su factura"})
                continue
            f = leidas[k]
            nif = f"{f['ruc_emisor']}-{f['dv_emisor']}" if f["dv_emisor"] else f["ruc_emisor"]
            t = con.execute("SELECT id FROM tercero WHERE tipo = 'PROVEEDOR' AND (nif = ? OR nif = ?)",
                            (nif, f["ruc_emisor"])).fetchone()
            tercero_id = t["id"] if t else terceros.crear(
                con, "PROVEEDOR", f["nombre_emisor"] or nif, nif, usuario=usuario, commit=False)
            # sin detalle de ítems en el CSV: una línea por tasa, con IVA incluido
            items = [Item(desc, monto, 1, tasa) for desc, monto, tasa in (
                ("Gravado 10% según Marangatú", f["gravado_10"] + f["iva_10"], 0.10),
                ("Gravado 5% según Marangatú", f["gravado_5"] + f["iva_5"], 0.05),
                ("Exento según Marangatú", f["exento"], 0)) if monto]
            if not items:
                saltadas.append({"clave": k, "numero": f["numero"], "motivo": "importe cero"})
                continue
            fid = facturas.registrar(
                con, "COMPRA", tercero_id, f["numero"], f["fecha"], items,
                timbrado=f["timbrado"] or None, condicion=f["condicion"], cuenta=cuenta,
                origen="INTEGRACION", cdc=f["cdc"] if validar_cdc(f["cdc"]) else None,
                usuario=usuario, commit=False)
            auditar(con, "registrar_desde_marangatu", "factura", fid, f["cdc"] or k, usuario)
            creadas.append({"factura_id": fid, "numero": f["numero"], "proveedor": f["nombre_emisor"],
                            "total": f["total"]})
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"creadas": creadas, "saltadas": saltadas}
