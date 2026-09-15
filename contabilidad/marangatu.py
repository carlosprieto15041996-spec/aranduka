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
        "f.gravado_5, f.iva_5, f.exento, f.exportacion, f.subtipo, f.total, t.nombre, t.nif "
        "FROM factura f JOIN tercero t ON t.id = f.tercero_id "
        "WHERE f.tipo = ? AND f.estado = 'REGISTRADA' AND f.fecha BETWEEN ? AND ? "
        "ORDER BY f.fecha, f.numero, f.id", (tipo, d, h),
    ):
        filas.append({**dict(f), "clase": "FAC", "signo": 1})
    for n in con.execute(
        "SELECT n.clase, n.fecha, n.numero, n.timbrado, n.gravado_10, n.iva_10, "
        "n.gravado_5, n.iva_5, n.exento, n.exportacion, 'LOCAL' AS subtipo, n.total, t.nombre, t.nif "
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
    neto = dict.fromkeys(("gravado_10", "iva_10", "gravado_5", "iva_5", "exento",
                          "exportacion", "total"), 0.0)
    for c in _comprobantes(con, tipo, periodo):
        tid, ident, dv = _id_tercero(c["nif"])
        fila = {
            "fecha": c["fecha"], "doc": c["clase"], "signo": c["signo"],
            "tipo_comprobante": TIPO_COMPROBANTE.get(c["clase"], 1),
            "timbrado": (c["timbrado"] or ""), "numero_comprobante": c["numero"],
            "tipo_identificacion": tid, "identificacion": ident, "dv": dv,
            "nombre": c["nombre"] or "SIN NOMBRE",
            "condicion": COND.get((c.get("condicion") or "CONTADO").upper(), 1),
            "subtipo": c.get("subtipo", "LOCAL"),
            # importes SIEMPRE positivos (la NC lleva su tipo 3)
            "gravado_10": _g(c["gravado_10"]), "iva_10": _g(c["iva_10"]),
            "gravado_5": _g(c["gravado_5"]), "iva_5": _g(c["iva_5"]),
            "exento": _g(c["exento"]), "exportacion": _g(c.get("exportacion", 0)),
            "total": _g(c["total"]),
        }
        filas.append(fila)
        for k in neto:
            neto[k] += c["signo"] * c.get(k, 0.0)
    neto = {k: round(v, 2) for k, v in neto.items()}
    return {"periodo": periodo, "desde": d, "hasta": h, "filas": filas, "totales": neto}


def libro_ventas(con: sqlite3.Connection, periodo: str) -> dict:
    return _libro(con, "VENTA", periodo)


def libro_compras(con: sqlite3.Connection, periodo: str) -> dict:
    return _libro(con, "COMPRA", periodo)


# --------------------------------------------------------------- formulario 120
def _periodo_anterior(periodo: str) -> str:
    anio, mes = int(periodo[:4]), int(periodo[5:7])
    anio, mes = (anio - 1, 12) if mes == 1 else (anio, mes - 1)
    return f"{anio:04d}-{mes:02d}"


_MAX_MESES_ARRASTRE = 24   # tope para no reconstruir sin límite en una base sin historial confirmado


def _hay_historial_hasta(con, periodo: str) -> bool:
    """¿Hubo algún comprobante hasta el final de `periodo` (inclusive)? Un mes
    sin movimiento propio NO corta la cadena de arrastre — solo la corta
    llegar a un punto sin ningún historial contable anterior."""
    _, h = _rango(periodo)
    return (con.execute("SELECT 1 FROM factura WHERE fecha <= ? LIMIT 1", (h,)).fetchone()
            or con.execute("SELECT 1 FROM nota WHERE fecha <= ? LIMIT 1", (h,)).fetchone()) is not None


def _saldo_favor_periodo_anterior(con, periodo: str, _profundidad: int = 0) -> tuple[float, str]:
    """Arrastra el saldo a favor mirando hacia atrás: si el período anterior ya
    está confirmado en `declaracion_iva`, usa ese número (CONFIRMADO). Si no,
    camina un período más atrás (hasta _MAX_MESES_ARRASTRE) reconstruyendo con
    formulario_120 en cadena, en vez de asumir 0 apenas el primero no esté
    confirmado — eso subestimaría el crédito en una base con backlog largo."""
    ant = _periodo_anterior(periodo)
    fila = con.execute("SELECT saldo_a_favor, confirmado FROM declaracion_iva WHERE periodo = ?",
                       (ant,)).fetchone()
    if fila is not None and fila["confirmado"]:
        return round(fila["saldo_a_favor"] or 0.0, 2), "CONFIRMADO"
    # si existe una fila pero está reabierta (confirmado=0), su saldo_a_favor
    # guardado quedó desactualizado apenas se tocó algo del período — no se
    # reutiliza: se recalcula igual que si no hubiera fila, para no arrastrar
    # un número que ya no refleja los comprobantes actuales de `ant`
    if _profundidad >= _MAX_MESES_ARRASTRE or not _hay_historial_hasta(con, ant):
        return 0.0, "SIN_DATOS"
    saldo_ant, _ = _saldo_favor_periodo_anterior(con, ant, _profundidad + 1)
    f_ant = formulario_120(con, ant, saldo_favor_anterior=saldo_ant)
    return f_ant["saldo_a_favor"], "ESTIMADO"


def formulario_120(con: sqlite3.Connection, periodo: str,
                   saldo_favor_anterior: float | None = None) -> dict:
    """Formulario 120: débito fiscal, crédito fiscal YA prorrateado (Ley 6380
    art. 87/88, vía `libros_fiscales.resumen_iva`) y el saldo a favor del
    período anterior, que se arrastra solo si no se pasa a mano.

    Simplificación conocida (fuera de alcance): el prorrateo legal se calcula
    sobre el promedio de los últimos 6 meses incluido el corriente; acá se
    calcula sobre un solo período, igual que antes de este cambio."""
    from . import libros_fiscales as lf
    from . import retenciones as _ret
    d, h = _rango(periodo)
    resumen = lf.resumen_iva(con, d, h)
    ret_sufrida_iva = _ret.libro(con, periodo, "SUFRIDA")["totales"]["iva"]
    ret_practicada_iva = _ret.libro(con, periodo, "PRACTICADA")["totales"]["iva"]
    if saldo_favor_anterior is None:
        saldo_favor_anterior, origen_saldo = _saldo_favor_periodo_anterior(con, periodo)
    else:
        origen_saldo = "MANUAL"
    v, c = resumen["ventas"], resumen["compras"]
    debito = resumen["debito_fiscal"]
    credito = resumen["credito_fiscal"]
    credito_ded = resumen["credito_fiscal_deducible"]
    saldo = round(debito - credito_ded - ret_sufrida_iva - saldo_favor_anterior, 2)
    return {
        "periodo": periodo,
        "retenciones_iva_sufridas": round(ret_sufrida_iva, 2),
        "retenciones_iva_practicadas": round(ret_practicada_iva, 2),
        "ventas_gravadas_10": v["gravado_10"], "debito_10": v["iva_10"],
        "ventas_gravadas_5": v["gravado_5"], "debito_5": v["iva_5"],
        "ventas_exentas": v["exento"], "ventas_exportacion": v.get("exportacion", 0.0),
        "total_debito_fiscal": debito,
        "compras_gravadas_10": c["gravado_10"], "credito_10": c["iva_10"],
        "compras_gravadas_5": c["gravado_5"], "credito_5": c["iva_5"],
        "compras_exentas": c["exento"], "compras_exportacion": c.get("exportacion", 0.0),
        "total_credito_fiscal": credito,
        "credito_fiscal_deducible": credito_ded,
        "prorrateo": resumen["prorrateo"],
        "saldo_favor_anterior": round(saldo_favor_anterior, 2),
        "saldo_favor_anterior_origen": origen_saldo,
        "iva_a_pagar": max(0.0, saldo),
        "saldo_a_favor": abs(min(0.0, saldo)),
        "resultado": "A PAGAR" if saldo > 0.005 else ("SALDO A FAVOR" if saldo < -0.005 else "SIN SALDO"),
    }


def confirmar_declaracion(con: sqlite3.Connection, periodo: str, usuario: str = "sistema") -> dict:
    """Congela el resultado del período (auto-arrastre incluido) en
    `declaracion_iva`, para que el período siguiente lo lea solo. No invalida
    en cascada confirmaciones posteriores — devuelve `periodos_a_revisar` para
    que el contador decida si hace falta recalcularlas a mano."""
    f = formulario_120(con, periodo)   # saldo_favor_anterior=None -> auto-arrastre
    existia = con.execute("SELECT 1 FROM declaracion_iva WHERE periodo = ?", (periodo,)).fetchone()
    con.execute(
        "INSERT INTO declaracion_iva (periodo, debito_fiscal, credito_fiscal, credito_fiscal_deducible, "
        "retenciones_iva_sufridas, saldo_favor_anterior, saldo_favor_anterior_origen, "
        "iva_a_pagar, saldo_a_favor, resultado, confirmado, confirmado_en, confirmado_por, actualizado_en) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,1,datetime('now'),?,datetime('now')) "
        "ON CONFLICT(periodo) DO UPDATE SET "
        "debito_fiscal=excluded.debito_fiscal, credito_fiscal=excluded.credito_fiscal, "
        "credito_fiscal_deducible=excluded.credito_fiscal_deducible, "
        "retenciones_iva_sufridas=excluded.retenciones_iva_sufridas, "
        "saldo_favor_anterior=excluded.saldo_favor_anterior, "
        "saldo_favor_anterior_origen=excluded.saldo_favor_anterior_origen, "
        "iva_a_pagar=excluded.iva_a_pagar, saldo_a_favor=excluded.saldo_a_favor, "
        "resultado=excluded.resultado, confirmado=1, confirmado_en=datetime('now'), "
        "confirmado_por=excluded.confirmado_por, actualizado_en=datetime('now')",
        (periodo, f["total_debito_fiscal"], f["total_credito_fiscal"], f["credito_fiscal_deducible"],
         f["retenciones_iva_sufridas"], f["saldo_favor_anterior"], f["saldo_favor_anterior_origen"],
         f["iva_a_pagar"], f["saldo_a_favor"], f["resultado"], usuario))
    con.execute(
        "INSERT INTO declaracion_iva_historial (periodo, accion, debito_fiscal, credito_fiscal, "
        "credito_fiscal_deducible, saldo_favor_anterior, iva_a_pagar, saldo_a_favor, usuario) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (periodo, "RECONFIRMADA" if existia else "CONFIRMADA", f["total_debito_fiscal"],
         f["total_credito_fiscal"], f["credito_fiscal_deducible"], f["saldo_favor_anterior"],
         f["iva_a_pagar"], f["saldo_a_favor"], usuario))
    con.commit()
    posteriores = [r["periodo"] for r in con.execute(
        "SELECT periodo FROM declaracion_iva WHERE periodo > ? AND confirmado = 1 ORDER BY periodo",
        (periodo,)).fetchall()]
    return {**obtener_declaracion(con, periodo), "periodos_a_revisar": posteriores}


def reabrir_periodo(con: sqlite3.Connection, periodo: str, usuario: str = "sistema") -> dict:
    n = con.execute("UPDATE declaracion_iva SET confirmado = 0, actualizado_en = datetime('now') "
                    "WHERE periodo = ? AND confirmado = 1", (periodo,)).rowcount
    if not n:
        raise ErrorMarangatu(f"No hay una declaración confirmada para {periodo}")
    con.execute(
        "INSERT INTO declaracion_iva_historial (periodo, accion, debito_fiscal, credito_fiscal, "
        "credito_fiscal_deducible, saldo_favor_anterior, iva_a_pagar, saldo_a_favor, usuario) "
        "SELECT periodo, 'REABIERTA', debito_fiscal, credito_fiscal, credito_fiscal_deducible, "
        "saldo_favor_anterior, iva_a_pagar, saldo_a_favor, ? FROM declaracion_iva WHERE periodo = ?",
        (usuario, periodo))
    con.commit()
    return obtener_declaracion(con, periodo)


def obtener_declaracion(con: sqlite3.Connection, periodo: str) -> dict | None:
    f = con.execute("SELECT * FROM declaracion_iva WHERE periodo = ?", (periodo,)).fetchone()
    return dict(f) if f else None


def _periodos_con_actividad(con, desde: str, hasta: str) -> list[str]:
    """AAAA-MM distintos con al menos una factura o nota, para confirmar_periodos_historicos."""
    filas = con.execute(
        "SELECT DISTINCT substr(fecha,1,7) AS p FROM factura WHERE fecha BETWEEN ? AND ? "
        "UNION SELECT DISTINCT substr(fecha,1,7) FROM nota WHERE fecha BETWEEN ? AND ? "
        "ORDER BY 1", (f"{desde}-01", f"{hasta}-31", f"{desde}-01", f"{hasta}-31")).fetchall()
    return [r["p"] for r in filas]


def confirmar_periodos_historicos(con: sqlite3.Connection, primer_periodo: str,
                                  ultimo_periodo: str, usuario: str = "sistema") -> list[dict]:
    """Confirma en orden cronológico todos los períodos con comprobantes entre
    `primer_periodo` y `ultimo_periodo` (inclusive). Paso de despliegue
    OBLIGATORIO en un cliente con historial: sin esto, el arrastre automático
    reconstruye en caliente con el tope de `_MAX_MESES_ARRASTRE` meses, lo que
    puede subestimar el saldo a favor en un estudio con backlog largo."""
    return [confirmar_declaracion(con, p, usuario=usuario)
            for p in _periodos_con_actividad(con, primer_periodo, ultimo_periodo)]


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
            subtipo = c.get("subtipo", "LOCAL")
            # importaciones/servicios del exterior no tienen RUC paraguayo, ni
            # numeración/timbrado del talonario local — no aplican esos checks
            if subtipo == "LOCAL":
                if tipo == "COMPRA" and not nif:
                    problemas.append({"comprobante": ref, "problema": "el proveedor no tiene RUC"})
                if not _RE_NUM_COMP.match(str(c["numero"] or "")):
                    problemas.append({"comprobante": ref,
                                      "problema": f"número no tiene formato 000-000-0000000: {c['numero']}"})
                if not (c["timbrado"] and str(c["timbrado"]).isdigit() and len(str(c["timbrado"])) == 8):
                    problemas.append({"comprobante": ref,
                                      "problema": f"timbrado inválido (8 dígitos): {c['timbrado']!r}"})
            if nif and "-" in nif:
                num, _, dv = nif.partition("-")
                if not dv.isdigit() or digito_verificador(num) != int(dv):
                    problemas.append({"comprobante": ref, "problema": f"RUC con DV incorrecto: {nif}"})
            if not (d <= c["fecha"] <= h):
                problemas.append({"comprobante": ref, "problema": f"fecha fuera del período: {c['fecha']}"})
            suma = round(c["gravado_10"] + c["iva_10"] + c["gravado_5"] + c["iva_5"] + c["exento"]
                        + c.get("exportacion", 0.0), 2)
            total_comparado = c["total"]
            if subtipo == "SERVICIO_EXTERIOR":
                # el IVA autoliquidado es un pasivo aparte con el fisco, no está
                # incluido en 'total' (lo que se le debe al proveedor exterior) —
                # ver facturas.calcular_totales(iva_incluido=False)
                total_comparado = c["total"] + c["iva_10"] + c["iva_5"]
            if abs(suma - round(total_comparado, 2)) > 0.5:
                problemas.append({"comprobante": ref,
                                  "problema": f"la suma de columnas ({suma}) no da el total ({c['total']})"})
            if c.get("exportacion", 0.0):
                problemas.append({"comprobante": ref, "problema":
                                  f"tiene exportación (Gs {c['exportacion']:,.0f}) que el archivo para "
                                  "la SET todavía no puede representar (columna no implementada — "
                                  "revisar a mano con el contador antes de presentar)".replace(",", ".")})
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
                        saldo_favor_anterior: float | None = None) -> dict:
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
