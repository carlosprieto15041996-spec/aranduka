"""Documentación para la SET/DNIT (Marangatú): libro de ventas, libro de
compras, formulario 120 y el **archivo de importación del Registro de
Comprobantes** (obligaciones 955/956, RG 90/2021).

Layout verificado contra la fuente primaria oficial: "Especificación Técnica
para Importación — Registro de Comprobantes de Ventas, Compras, Ingresos y/o
Egresos" (SET/DNIT, versión 1, junio 2021) —
https://www.dnit.gov.py/documents/44828/0/Especificaciones+T%C3%A9cnicas+para+registro+de+comprobantes+en+Marangatu.pdf
Puntos clave confirmados ahí (investigación 2026-09-15, ver memoria
[[aranduka-fiscal]] para el detalle completo y lo que quedó sin confirmar):
  - Delimitador: coma (CSV) o tabulador (TXT), UTF-8. El propio anexo de
    ejemplo del documento usa ";" — contradicción interna de la SET, sin
    corrección oficial hallada. Configurable (`marangatu_delimitador`,
    default ",") por si Marangatú rechaza uno de los dos.
  - Nombre de archivo: `<RUC sin DV>_REG_MMAAAA_XXXXX` (mensual, obl. 955). La
    obligación 956 (anual) no está soportada — `_rango()` solo entiende
    AAAA-MM, ver `_nombre_archivo()`. Va comprimido en un ZIP con el mismo
    nombre. Sin fila de encabezado. Máx. 5.000 filas.
  - Los comprobantes electrónicos (SIFEN/E-kuatia) y las compras de servicio
    del exterior sin autoliquidar (el extracto de tarjeta es el respaldo) ya
    los tiene Marangatú por otra vía: SOLO el archivo (`archivo_ventas`/
    `archivo_compras`/`validar`, vía `_excluir_de_archivo()`) los excluye —
    el libro de ventas/compras LEGAL (`libro_ventas`/`libro_compras`, usado
    también por el Excel/Hechauka/el endpoint `/libro-ventas`) sigue
    mostrando todo lo registrado, como corresponde a un libro contable.
  - Montos: SOLO 4 columnas por comprobante — gravado 10% (IVA incluido),
    gravado 5% (IVA incluido), "no gravado o exento", total. NO hay columna
    de IVA aparte ni de exportación: exportación se declara junto con lo
    exento (no hay otro casillero — ver `validar()`).
  - NC/ND: importe SIEMPRE positivo (nada de restarlo acá — eso lo hace la
    liquidación del formulario 120), y llevan obligatoriamente el número +
    timbrado del comprobante que corrigen.

Las notas de crédito y débito van como comprobantes propios (código 110/111)
con **importes positivos**.
"""
from __future__ import annotations

import calendar
import io
import sqlite3
import zipfile
from datetime import date

from . import config
from .ruc import digito_verificador

# Tabla 3 (Especificación Técnica RG 90/2021, pág. 12): tipo de identificación
TIPO_ID_RUC = 11
TIPO_ID_CI = 12
TIPO_ID_PASAPORTE = 13
TIPO_ID_CI_EXTRANJERO = 14
TIPO_ID_SIN_NOMBRE = 15       # "consumidor final" / venta sin identificar
TIPO_ID_DIPLOMATICO = 16
TIPO_ID_TRIBUTARIA_EXTERIOR = 17   # documentado para el comprobante 202 (egresos);
# DUDOSO si aplica también a un proveedor exterior bajo 101/107 (ventas/compras)
# — no confirmado en la especificación, ver nota en _id_tercero().

# Tabla 4 (mismo documento): tipo de comprobante — bloque ventas/compras 101-112
TIPO_COMPROBANTE = {
    "FAC": 109,
    "NC": 110,
    "ND": 111,
    "AUTOFACTURA": 101,             # servicio del exterior autoliquidado
    "DESPACHO_IMPORTACION": 107,    # subtipo IMPORTACION
}
# Tabla 2: condición de la operación
COND = {"CONTADO": 1, "CREDITO": 2}

# Orden exacto de campos (Especificación Técnica RG 90/2021, págs. 7-8).
# Ventas = 19 campos; Compras = los mismos + "no_imputa" (posición 18, sin
# equivalente en Ventas) = 20 campos.
CAMPOS_VENTAS = [
    "tipo_registro", "tipo_identificacion", "identificacion", "nombre",
    "tipo_comprobante", "fecha", "timbrado", "numero_comprobante",
    "gravado_10", "gravado_5", "exento", "total", "condicion",
    "moneda_extranjera", "imputa_iva", "imputa_ire", "imputa_irp",
    "numero_asociado", "timbrado_asociado",
]
_POS_NO_IMPUTA = CAMPOS_VENTAS.index("numero_asociado")   # "no_imputa" va justo antes
CAMPOS_COMPRAS = CAMPOS_VENTAS[:_POS_NO_IMPUTA] + ["no_imputa"] + CAMPOS_VENTAS[_POS_NO_IMPUTA:]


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


def _id_tercero(nif: str | None, es_exterior: bool = False) -> tuple[int, str, str]:
    """(tipo_identificacion Tabla 3, identificación SIN dígito verificador, dv).

    DUDOSO: el único código documentado para "exterior" (17 IDENTIFICACIÓN
    TRIBUTARIA) está atado en la especificación al comprobante 202, que es de
    Egresos, no de Compras — no hay confirmación oficial de que aplique acá
    (comprobantes 101/107). Se usa de todos modos cuando `es_exterior=True` y
    no hay un nif con formato RUC: es la opción menos mala frente a etiquetar
    un proveedor con nombre conocido (AWS, Google) como TIPO_ID_SIN_NOMBRE
    ("consumidor final" / venta sin identificar), que es contradictorio
    cuando sí se conoce y se declara su nombre. Confirmar con el contador
    antes de depender de esto para importaciones/servicio del exterior con
    volumen alto.
    """
    nif = (nif or "").strip()
    num, _, dv = nif.partition("-") if nif else ("", "", "")
    num = num.strip()
    if dv:
        return TIPO_ID_RUC, num, dv.strip()
    if num:
        # sin guion: si tiene 5+ dígitos lo tratamos como RUC, si no como CI
        return (TIPO_ID_RUC if len(num) >= 6 else TIPO_ID_CI), num, ""
    if es_exterior:
        return TIPO_ID_TRIBUTARIA_EXTERIOR, "0", ""
    return TIPO_ID_SIN_NOMBRE, "0", ""


def _tipo_comprobante_de(clase: str, subtipo: str = "LOCAL") -> int:
    """Código Tabla 4 según la clase del comprobante (FAC/NC/ND) y, para FAC,
    el subtipo de la factura (importación/servicio del exterior tienen su
    propio código; una venta siempre es LOCAL)."""
    if clase in ("NC", "ND"):
        return TIPO_COMPROBANTE[clase]
    if subtipo == "IMPORTACION":
        return TIPO_COMPROBANTE["DESPACHO_IMPORTACION"]
    if subtipo == "SERVICIO_EXTERIOR":
        return TIPO_COMPROBANTE["AUTOFACTURA"]
    return TIPO_COMPROBANTE["FAC"]


def _imputa_flags(ficha: dict | None) -> tuple[str, str, str]:
    """(IMPUTA_IVA, IMPUTA_IRE, IMPUTA_IRP-RSP) — Tabla 5 (S/N), según el
    régimen fiscal del cliente (`empresa.regimen_iva`/`regimen_renta`, que
    viven en la base de control — `ficha` se la pasa quien tenga esa base a
    mano, ver `api/main.py::_ficha_fiscal_actual`).

    Sin `ficha` (llamada directa, scripts, tests): asume el caso más común —
    IVA general + IRE general, sin IRP-RSP. DUDOSO: no cubre un cliente mixto
    (p. ej. con ingresos alcanzados por más de un régimen de renta en el mismo
    comprobante) — confirmar con el contador antes de depender de esto para
    un cliente que no sea el caso general."""
    if ficha is None:
        return "S", "S", "N"
    iva = "N" if (ficha.get("regimen_iva") or "").lower() == "ninguno" else "S"
    renta = (ficha.get("regimen_renta") or "").lower()
    ire = "S" if renta in ("ire_general", "ire_simple") else "N"
    # la columna es "IMPUTA AL IRP-RSP": cubre tanto el IRP como el Régimen
    # Simplificado para Pequeñas Empresas (RESIMPLE), no solo IRP puro
    irp = "S" if renta in ("irp", "resimple") else "N"
    return iva, ire, irp


def _nombre_archivo(con, periodo: str, xxxxx: str) -> str:
    """<RUC sin DV>_REG_MMAAAA_XXXXX (mensual, obl. 955).

    La obligación 956 (registro ANUAL, `periodo` de 4 dígitos) NO está
    soportada todavía: `_rango()` — que usan `archivo_ventas`/`archivo_compras`/
    `validar()` — solo entiende AAAA-MM y rechaza un `periodo` de 4 dígitos
    antes de llegar acá, así que un formato de nombre para esa obligación
    sería código muerto sin la reescritura de `_rango()` que hace falta para
    soportar un rango de todo un año."""
    anio, mes = periodo[:4], int(periodo[5:7])
    ruc = (config.get(con, "fe_ruc", "") or "").strip()
    return f"{ruc}_REG_{mes:02d}{anio}_{xxxxx}"


# --------------------------------------------------------------- comprobantes
# `_comprobantes()`/`_libro()`/`libro_ventas()`/`libro_compras()` alimentan
# DOS consumidores con reglas distintas: el libro legal de ventas/compras
# (Excel, Hechauka, `GET /marangatu/{periodo}/libro-ventas`, el CLI) tiene que
# mostrar TODO comprobante registrado — es el libro contable, no el archivo de
# importación. Solo el archivo RG 90/2021 en sí (`archivo_ventas`/
# `archivo_compras`/`validar`) debe excluir lo que Marangatú ya integra por
# otra vía. Por eso el filtro NO va en el SQL de `_comprobantes()`: se aplica
# aparte, con `_excluir_de_archivo()`, solo donde corresponde.
def _comprobantes(con, tipo, periodo):
    d, h = _rango(periodo)
    filas = []
    for f in con.execute(
        "SELECT f.fecha, f.numero, f.timbrado, f.condicion, f.gravado_10, f.iva_10, "
        "f.gravado_5, f.iva_5, f.exento, f.exportacion, f.subtipo, f.autoliquidar_iva, "
        "f.total, f.de_id, t.nombre, t.nif, t.es_exterior "
        "FROM factura f JOIN tercero t ON t.id = f.tercero_id "
        "WHERE f.tipo = ? AND f.estado = 'REGISTRADA' AND f.fecha BETWEEN ? AND ? "
        "ORDER BY f.fecha, f.numero, f.id", (tipo, d, h),
    ):
        filas.append({**dict(f), "clase": "FAC", "signo": 1,
                      "numero_asociado": None, "timbrado_asociado": None})
    for n in con.execute(
        "SELECT n.clase, n.fecha, n.numero, n.timbrado, n.gravado_10, n.iva_10, "
        "n.gravado_5, n.iva_5, n.exento, n.exportacion, 'LOCAL' AS subtipo, "
        "0 AS autoliquidar_iva, n.total, n.de_id, t.nombre, t.nif, t.es_exterior, "
        "fo.numero AS numero_asociado, fo.timbrado AS timbrado_asociado "
        "FROM nota n JOIN tercero t ON t.id = n.tercero_id "
        "LEFT JOIN factura fo ON fo.id = n.factura_id "
        "WHERE n.tipo = ? AND n.estado = 'REGISTRADA' AND n.fecha BETWEEN ? AND ? "
        "ORDER BY n.fecha, n.numero, n.id", (tipo, d, h),
    ):
        filas.append({**dict(n), "condicion": "CONTADO",
                      "signo": -1 if n["clase"] == "NC" else 1})
    filas.sort(key=lambda x: (x["fecha"], x["numero"]))
    return filas


def _excluir_de_archivo(comprobantes: list[dict]) -> list[dict]:
    """De la lista de `_comprobantes()`, saca lo que Marangatú YA tiene por
    otra vía y que el archivo RG 90/2021 no debe duplicar: comprobantes
    (factura o nota) con documento electrónico propio (SIFEN/e-Kuatia), y
    compras de servicio del exterior que NO se autoliquidaron (el extracto de
    tarjeta/banco es el respaldo — no hay nada propio que esta empresa emita
    para ese caso). NO se usa para el libro de ventas/compras legal, que
    tiene que mostrar todo lo registrado."""
    return [c for c in comprobantes
            if not c.get("de_id")
            and not (c.get("subtipo") == "SERVICIO_EXTERIOR" and not c.get("autoliquidar_iva"))]


def _libro(con, tipo, periodo):
    d, h = _rango(periodo)
    filas = []
    neto = dict.fromkeys(("gravado_10", "iva_10", "gravado_5", "iva_5", "exento",
                          "exportacion", "total"), 0.0)
    for c in _comprobantes(con, tipo, periodo):
        tid, ident, dv = _id_tercero(c["nif"], bool(c.get("es_exterior")))
        subtipo = c.get("subtipo", "LOCAL")
        autoliq = bool(c.get("autoliquidar_iva"))
        fila = {
            "fecha": c["fecha"], "doc": c["clase"], "signo": c["signo"],
            "tipo_comprobante": _tipo_comprobante_de(c["clase"], subtipo),
            "timbrado": (c["timbrado"] or ""), "numero_comprobante": c["numero"],
            "tipo_identificacion": tid, "identificacion": ident, "dv": dv,
            "nombre": c["nombre"] or "SIN NOMBRE",
            "condicion": COND.get((c.get("condicion") or "CONTADO").upper(), 1),
            "subtipo": subtipo, "autoliquidar_iva": autoliq, "de_id": c.get("de_id"),
            # operación con un proveedor/cliente del exterior (importación,
            # o servicio del exterior facturado en moneda extranjera)
            "moneda_extranjera": "S" if subtipo in ("IMPORTACION", "SERVICIO_EXTERIOR") else "N",
            "numero_asociado": c.get("numero_asociado"),
            "timbrado_asociado": c.get("timbrado_asociado"),
            # importes SIEMPRE positivos (la NC/ND se distingue por "doc"/"signo")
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
    """Libro legal de ventas del período: TODO comprobante registrado (incluye
    los electrónicos — para el archivo RG 90/2021 en sí, ver `archivo_ventas`)."""
    return _libro(con, "VENTA", periodo)


def libro_compras(con: sqlite3.Connection, periodo: str) -> dict:
    """Libro legal de compras del período: TODO comprobante registrado (incluye
    los electrónicos — para el archivo RG 90/2021 en sí, ver `archivo_compras`)."""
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
    """Revisa que cada comprobante que VA A IR en el archivo (ver
    `_excluir_de_archivo`) cumpla las reglas de la SET antes de generarlo."""
    problemas = []
    d, h = _rango(periodo)
    vistos: dict = {}
    for tipo in ("VENTA", "COMPRA"):
        for c in _excluir_de_archivo(_comprobantes(con, tipo, periodo)):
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
                                  f"tiene exportación (Gs {c['exportacion']:,.0f}) que el layout oficial "
                                  "de la RG 90/2021 no tiene columna propia para representar — se declara "
                                  "junto con lo exento (revisar con el contador si corresponde un "
                                  "tratamiento distinto, p. ej. régimen de exportación de bienes vía "
                                  "Aduanas/DNA, fuera del alcance de este archivo)".replace(",", ".")})
            if c["clase"] in ("NC", "ND") and not c.get("numero_asociado"):
                problemas.append({"comprobante": ref, "problema":
                                  "es una nota de crédito/débito sin el comprobante que corrige "
                                  "(nota.factura_id) — la RG 90/2021 exige ese número y timbrado"})
            iva10_ok = abs(c["iva_10"] - c["gravado_10"] * 0.10) <= max(1.0, c["gravado_10"] * 0.001)
            if c["gravado_10"] and not iva10_ok:
                problemas.append({"comprobante": ref, "problema": "el IVA 10% no coincide con la base"})
            k = (tipo, c["clase"], c["numero"])
            if k in vistos:
                problemas.append({"comprobante": ref, "problema": "comprobante duplicado"})
            vistos[k] = True
    return {"periodo": periodo, "ok": not problemas, "errores": problemas}


# --------------------------------------------------------------- archivo SET
def _linea(fila: dict, tipo_registro: int, campos: list[str], delimitador: str,
           imputa: tuple[str, str, str]) -> str:
    imputa_iva, imputa_ire, imputa_irp = imputa
    m = {
        "tipo_registro": tipo_registro,
        "tipo_identificacion": fila["tipo_identificacion"],
        "identificacion": fila["identificacion"],
        "nombre": (fila["nombre"] or "SIN NOMBRE").upper().replace(delimitador, " ")[:250],
        "tipo_comprobante": fila["tipo_comprobante"],
        "fecha": _fecha_set(fila["fecha"]),
        "timbrado": fila["timbrado"],
        "numero_comprobante": fila["numero_comprobante"],
        # únicas 4 columnas de monto del layout: gravado 10%/5% con IVA
        # incluido (bruto), "no gravado o exento" (acá va también lo que
        # tengamos como exportación: no hay columna propia, ver validar()) y
        # total
        "gravado_10": fila["gravado_10"] + fila["iva_10"],
        "gravado_5": fila["gravado_5"] + fila["iva_5"],
        "exento": fila["exento"] + fila.get("exportacion", 0),
        # en un SERVICIO_EXTERIOR autoliquidado, 'total' (lo que se le debe al
        # proveedor exterior) excluye a propósito el IVA autoliquidado — pero
        # gravado_10/gravado_5 de arriba SÍ lo incluyen (son "con IVA
        # incluido" por definición del layout), así que hay que sumarlo acá
        # también o la fila queda internamente inconsistente (gravado+exento
        # != total, lo mismo que validar() ya corrige para su propio chequeo)
        "total": fila["total"] + (fila["iva_10"] + fila["iva_5"]
                                  if fila.get("subtipo") == "SERVICIO_EXTERIOR" else 0),
        "condicion": fila["condicion"],
        "moneda_extranjera": fila.get("moneda_extranjera", "N"),
        "imputa_iva": imputa_iva, "imputa_ire": imputa_ire, "imputa_irp": imputa_irp,
        "no_imputa": "N",
        "numero_asociado": fila.get("numero_asociado") or "",
        "timbrado_asociado": fila.get("timbrado_asociado") or "",
    }
    return delimitador.join(str(m[c]) for c in campos)


def _delimitador(con) -> str:
    # la propia especificación técnica se contradice (instrucción=coma,
    # ejemplo del anexo=punto y coma) — configurable por si Marangatú rechaza
    # una de las dos en la práctica. Si alguien deja el parámetro vacío por
    # error, un delimitador "" haría .replace("", " ") (mete un espacio entre
    # cada letra) y "".join(...) (borra los separadores de campo) — se cae al
    # default en vez de generar un archivo corrupto.
    return config.get(con, "marangatu_delimitador", ",") or ","


def archivo_ventas(con: sqlite3.Connection, periodo: str, ficha: dict | None = None) -> str:
    lib = libro_ventas(con, periodo)
    delim, imputa = _delimitador(con), _imputa_flags(ficha)
    filas = _excluir_de_archivo(lib["filas"])
    return "\r\n".join(_linea(f, 1, CAMPOS_VENTAS, delim, imputa) for f in filas)


def archivo_compras(con: sqlite3.Connection, periodo: str, ficha: dict | None = None) -> str:
    lib = libro_compras(con, periodo)
    delim, imputa = _delimitador(con), _imputa_flags(ficha)
    filas = _excluir_de_archivo(lib["filas"])
    return "\r\n".join(_linea(f, 2, CAMPOS_COMPRAS, delim, imputa) for f in filas)


def paquete_marangatu(con: sqlite3.Connection, periodo: str, ficha: dict | None = None) -> bytes:
    """ZIP de conveniencia con los 2 archivos (nombre `<RUC>_REG_MMAAAA_XXXXX`,
    RG 90/2021) + `validacion.txt` aparte (uso interno, no es parte del
    estándar). OJO al subir a Marangatú: la especificación pide cada .txt
    comprimido en SU PROPIO zip con el mismo nombre — hay que separarlos de
    este zip combinado antes de importar, no subir este zip tal cual."""
    val = validar(con, periodo)
    nom_ventas = _nombre_archivo(con, periodo, "V0001")
    nom_compras = _nombre_archivo(con, periodo, "C0001")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{nom_ventas}.txt", archivo_ventas(con, periodo, ficha))
        z.writestr(f"{nom_compras}.txt", archivo_compras(con, periodo, ficha))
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
