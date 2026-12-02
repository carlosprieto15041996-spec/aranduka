"""Facturación electrónica de Paraguay (SIFEN).

Genera el Documento Electrónico (DE): calcula el CDC de 44 dígitos, arma un XML
con la estructura de SIFEN (subconjunto representativo) y lo transmite mediante
un `Transmisor`.

`TransmisorSimulado` aprueba localmente (desarrollo y pruebas). Con el
certificado del emisor cargado (`ARANDUKA_FE_CERT_P12` / `ARANDUKA_FE_CERT_PASS`)
`transmitir` usa `TransmisorSIFEN`: firma el DE (XMLDSig, `firmar`), le agrega el
QR definitivo y lo envía al web service `siRecepDE` con TLS mutuo.
"""
from __future__ import annotations

import base64
import hashlib
import html
import os
import re
import secrets
import sqlite3
from datetime import date, datetime

from . import config
from .db import auditar
from .ruc import digito_verificador

QR_BASE = "https://ekuatia.set.gov.py/consultas/qr"
QR_BASE_TEST = "https://ekuatia.set.gov.py/consultas-test/qr"

TIPOS_DE = {
    "01": "Factura electrónica",
    "04": "Autofactura electrónica",
    "05": "Nota de crédito electrónica",
    "06": "Nota de débito electrónica",
    "07": "Nota de remisión electrónica",
}


class ErrorFE(Exception):
    pass


class ErrorConexionSIFEN(ErrorFE):
    """No hubo respuesta de la SET (sin red, timeout, servidor caído). El DE
    pudo haber llegado o no: antes de reenviarlo hay que consultarlo."""


class DEPendiente(ErrorFE):
    """El DE quedó firmado y pendiente de envío; se reintenta más tarde."""


# --------------------------------------------------------------- emisor
# Datos del emisor que pide el esquema de SIFEN además de los básicos. Se cargan
# en la pantalla Factura electrónica; sin ellos se puede generar el DE de
# siempre, pero no firmarlo ni enviarlo a la SET.
FE_EMISOR_SIFEN = {
    "fe_timbrado_inicio": "Fecha de inicio de vigencia del timbrado",
    "fe_direccion": "Dirección del establecimiento",
    "fe_departamento": "Código del departamento",
    "fe_distrito": "Código del distrito",
    "fe_distrito_desc": "Nombre del distrito",
    "fe_ciudad": "Código de la ciudad",
    "fe_ciudad_desc": "Nombre de la ciudad",
    "fe_telefono": "Teléfono",
    "fe_email": "Email",
    "fe_actividad_codigo": "Código de la actividad económica",
    "fe_actividad_desc": "Descripción de la actividad económica",
    "fe_csc": "Código de Seguridad del Contribuyente (CSC)",
}
FE_EMISOR_OPCIONAL = ("fe_nombre_fantasia", "fe_num_casa", "fe_denominacion_suc",
                      "fe_tipo_regimen", "fe_tipo_transaccion", "fe_presencia")

# Catálogos del Manual Técnico SIFEN v150 (solo los que usa Aranduka).
DEPARTAMENTOS = {
    "1": "CAPITAL", "2": "CONCEPCION", "3": "SAN PEDRO", "4": "CORDILLERA", "5": "GUAIRA",
    "6": "CAAGUAZU", "7": "CAAZAPA", "8": "ITAPUA", "9": "MISIONES", "10": "PARAGUARI",
    "11": "ALTO PARANA", "12": "CENTRAL", "13": "NEEMBUCU", "14": "AMAMBAY",
    "15": "PTE. HAYES", "16": "BOQUERON", "17": "ALTO PARAGUAY", "18": "CANINDEYU",
}
TIPOS_TRANSACCION = {
    "1": "Venta de mercadería", "2": "Prestación de servicios",
    "3": "Mixto (Venta de mercadería y servicios)", "4": "Venta de activo fijo",
}
PRESENCIAS = {"1": "Operación presencial", "2": "Operación electrónica",
              "3": "Operación telemarketing", "4": "Venta a domicilio", "9": "Otro"}
TIPOS_EMISION = {"1": "Normal", "2": "Contingencia"}
# motivos de Aranduka (notas.MOTIVOS) -> iMotEmi de SIFEN
MOTIVOS_NCDE = {
    "ANULACION": ("2", "Devolución"),
    "DEVOLUCION": ("2", "Devolución"),
    "DESCUENTO": ("3", "Descuento"),
    "BONIFICACION": ("4", "Bonificación"),
    "AJUSTE": ("8", "Ajuste de precio"),
    "INTERESES": ("8", "Ajuste de precio"),
}


def ambiente_sifen(con: sqlite3.Connection) -> str:
    """'test' o 'produccion': lo configurado en la empresa o, si no, SIFEN_ENV
    ('test' | 'prod')."""
    amb = (config.get(con, "fe_ambiente", "") or "").strip()
    if not amb:
        amb = {"prod": "produccion", "produccion": "produccion"}.get(
            os.environ.get("SIFEN_ENV", "").strip().lower(), "test")
    return amb


_ENV_EMISOR = {"fe_timbrado": "SIFEN_TIMBRADO_NUMERO",
               "fe_timbrado_inicio": "SIFEN_TIMBRADO_FECHA_INICIO",
               "fe_csc": "SIFEN_CSC_TOKEN", "fe_id_csc": "SIFEN_CSC_ID"}


def _cfg(con, clave: str, defecto=None):
    """Configuración de la empresa; si está vacía, la variable SIFEN_* equivalente."""
    v = config.get(con, clave, defecto)
    if (v is None or str(v).strip() == "") and clave in _ENV_EMISOR:
        v = os.environ.get(_ENV_EMISOR[clave], "").strip() or v
    return v


def emisor_config(con: sqlite3.Connection) -> dict:
    c = {k: _cfg(con, k) for k in (
        "fe_ruc", "fe_dv", "fe_razon_social", "fe_timbrado", "fe_establecimiento",
        "fe_punto", "fe_tipo_contribuyente", "fe_tipo_emision", "fe_ambiente")}
    faltan = [k for k, v in c.items() if not v]
    if faltan:
        raise ErrorFE(f"Faltan parámetros del emisor: {', '.join(faltan)}")
    for k in (*FE_EMISOR_SIFEN, *FE_EMISOR_OPCIONAL):
        c[k] = (_cfg(con, k, "") or "").strip()
    c["fe_ambiente"] = ambiente_sifen(con)
    return c


def validar_para_sifen(emisor: dict, tipo_de: str, cdc_asociado: str | None = None) -> None:
    faltan = faltantes_sifen(emisor)
    if faltan:
        raise ErrorFE("Para enviar a la SET faltan datos del emisor: " + "; ".join(faltan))
    if tipo_de in ("05", "06") and not cdc_asociado:
        raise ErrorFE("La nota de crédito/débito tiene que referirse a una factura electrónica "
                      "(CDC de la factura asociada)")


def faltantes_sifen(emisor: dict) -> list[str]:
    """Datos del emisor que faltan para que la SET acepte el DE."""
    faltan = [txt for k, txt in FE_EMISOR_SIFEN.items() if not emisor.get(k)]
    if emisor.get("fe_departamento") and emisor["fe_departamento"] not in DEPARTAMENTOS:
        faltan.append("Código de departamento válido (1 a 18)")
    return faltan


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
def _num(x: float, dec: int = 8) -> str:
    """Número para el XML: sin exponente ni ceros de más (1100000, 0.5, 90909.09090909)."""
    s = f"{round(float(x), dec):.{dec}f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _tag(nombre: str, valor) -> str:
    return f"<{nombre}>{html.escape(str(valor), quote=False)}</{nombre}>"


def _grupo(nombre: str, *hijos: str) -> str:
    return f"<{nombre}>" + "".join(h for h in hijos if h) + f"</{nombre}>"


def _receptor(de: dict) -> str:
    ruc = "".join(ch for ch in str(de.get("ruc_receptor") or "") if ch.isdigit() or ch == "-")
    nombre = (de.get("nombre_receptor") or "").strip()
    if ruc:
        base, _, dv = ruc.partition("-")
        dv = dv or str(digito_verificador(base))
        # RUC desde 80.000.000 = persona jurídica (criterio de la SET)
        tipo_cont = "2" if int(base) >= 80_000_000 else "1"
        return _grupo(
            "gDatRec", _tag("iNatRec", 1), _tag("iTiOpe", 1),
            _tag("cPaisRec", "PRY"), _tag("dDesPaisRe", "Paraguay"),
            _tag("iTiContRec", tipo_cont), _tag("dRucRec", int(base)), _tag("dDVRec", dv),
            _tag("dNomRec", nombre or "Sin Nombre"))
    return _grupo(
        "gDatRec", _tag("iNatRec", 2), _tag("iTiOpe", 2),
        _tag("cPaisRec", "PRY"), _tag("dDesPaisRe", "Paraguay"),
        _tag("iTipIDRec", 5), _tag("dDTipIDRec", "Innominado"), _tag("dNumIDRec", "0"),
        _tag("dNomRec", nombre or "Sin Nombre"))


def _emisor(emisor: dict) -> str:
    dep = emisor.get("fe_departamento", "")
    act = emisor.get("fe_actividad_codigo", "")
    return _grupo(
        "gEmis",
        _tag("dRucEm", int(emisor["fe_ruc"])), _tag("dDVEmi", emisor["fe_dv"]),
        _tag("iTipCont", emisor["fe_tipo_contribuyente"]),
        _tag("cTipReg", emisor["fe_tipo_regimen"]) if emisor.get("fe_tipo_regimen") else "",
        _tag("dNomEmi", emisor["fe_razon_social"]),
        _tag("dNomFanEmi", emisor["fe_nombre_fantasia"]) if emisor.get("fe_nombre_fantasia") else "",
        _tag("dDirEmi", emisor.get("fe_direccion", "")),
        _tag("dNumCas", emisor.get("fe_num_casa") or "0"),
        _tag("cDepEmi", dep), _tag("dDesDepEmi", DEPARTAMENTOS.get(dep, "")),
        _tag("cDisEmi", emisor.get("fe_distrito", "")),
        _tag("dDesDisEmi", emisor.get("fe_distrito_desc", "")),
        _tag("cCiuEmi", emisor.get("fe_ciudad", "")),
        _tag("dDesCiuEmi", emisor.get("fe_ciudad_desc", "")),
        _tag("dTelEmi", emisor.get("fe_telefono", "")),
        _tag("dEmailE", (emisor.get("fe_email", "") or "").split(",")[0].strip()),
        _tag("dDenSuc", emisor["fe_denominacion_suc"]) if emisor.get("fe_denominacion_suc") else "",
        _grupo("gActEco", _tag("cActEco", act),
               _tag("dDesActEco", emisor.get("fe_actividad_desc", ""))) if act else "",
    )


def _item(it: dict) -> tuple[str, dict]:
    """gCamItem de un ítem (precio con IVA incluido) y sus importes para los totales."""
    cant, pu = it["cantidad"], it["precio_unitario"]
    tasa = int(round(it["iva"] * 100))
    total = round(cant * pu, 8)
    if tasa:
        base = round(total / (1 + tasa / 100), 8)
        liq = round(base * tasa / 100, 8)
        afec, des_afec, prop = 1, "Gravado IVA", 100
    else:
        base = liq = 0.0
        afec, des_afec, prop = 3, "Exento", 0
    xml = _grupo(
        "gCamItem",
        _tag("dCodInt", it["codigo"]) if it.get("codigo") else "",
        _tag("dDesProSer", it["descripcion"]),
        _tag("cUniMed", 77), _tag("dDesUniMed", "UNI"),
        _tag("dCantProSer", _num(cant, 4)),
        _grupo("gValorItem",
               _tag("dPUniProSer", _num(pu)), _tag("dTotBruOpeItem", _num(total)),
               _grupo("gValorRestaItem",
                      _tag("dDescItem", 0), _tag("dDescGloItem", 0),
                      _tag("dAntPreUniIt", 0), _tag("dAntGloPreUniIt", 0),
                      _tag("dTotOpeItem", _num(total)))),
        _grupo("gCamIVA",
               _tag("iAfecIVA", afec), _tag("dDesAfecIVA", des_afec),
               _tag("dPropIVA", prop), _tag("dTasaIVA", tasa),
               _tag("dBasGravIVA", _num(base)), _tag("dLiqIVAItem", _num(liq)),
               _tag("dBasExe", 0)),
    )
    return xml, {"tasa": tasa, "total": total, "base": base, "liq": liq}


def _totales(importes: list[dict]) -> tuple[str, float, float]:
    def suma(campo, tasa=None, exento=False):
        return sum(i[campo] for i in importes
                   if (exento and i["tasa"] == 0) or (not exento and i["tasa"] == tasa))
    sub_exe = suma("total", exento=True)
    sub5, sub10 = suma("total", 5), suma("total", 10)
    iva5, iva10 = round(suma("liq", 5)), round(suma("liq", 10))
    base5, base10 = round(suma("base", 5)), round(suma("base", 10))
    tot_ope = round(sub_exe + sub5 + sub10)
    tot_iva = iva5 + iva10
    xml = _grupo(
        "gTotSub",
        _tag("dSubExe", _num(round(sub_exe))), _tag("dSubExo", 0),
        _tag("dSub5", _num(round(sub5))), _tag("dSub10", _num(round(sub10))),
        _tag("dTotOpe", tot_ope), _tag("dTotDesc", 0), _tag("dTotDescGlotem", 0),
        _tag("dTotAntItem", 0), _tag("dTotAnt", 0), _tag("dPorcDescTotal", 0),
        _tag("dDescTotal", 0), _tag("dAnticipo", 0), _tag("dRedon", 0),
        _tag("dTotGralOpe", tot_ope),
        _tag("dIVA5", iva5), _tag("dIVA10", iva10),
        _tag("dLiqTotIVA5", 0), _tag("dLiqTotIVA10", 0),
        _tag("dTotIVA", tot_iva),
        _tag("dBaseGrav5", base5), _tag("dBaseGrav10", base10),
        _tag("dTBasGraIVA", base5 + base10),
    )
    return xml, tot_ope, tot_iva


TIPOS_ID_VENDEDOR = {"1": "Cédula paraguaya", "2": "Pasaporte", "3": "Cédula extranjera",
                     "4": "Carnet de residencia"}
NATURALEZA_VENDEDOR = {"1": "No contribuyente", "2": "Extranjero"}


def _autofactura(emisor: dict, v: dict) -> str:
    """gCamAE: datos del vendedor no obligado y del lugar de la transacción
    (Manual Técnico v150). Dirección/departamento/ciudad del vendedor: los que
    se carguen; si faltan, los del emisor (lugar de la operación)."""
    nat = str(v.get("naturaleza") or "1")
    tid = str(v.get("tipo_id") or "1")
    dep = str(v.get("departamento") or emisor.get("fe_departamento", ""))
    ciu = str(v.get("ciudad") or emisor.get("fe_ciudad", ""))
    ciu_d = v.get("ciudad_desc") or emisor.get("fe_ciudad_desc", "")
    dir_v = v.get("direccion") or emisor.get("fe_direccion", "")
    return _grupo(
        "gCamAE",
        _tag("iNatVen", nat), _tag("dDesNatVen", NATURALEZA_VENDEDOR.get(nat, "No contribuyente")),
        _tag("iTipIDVen", tid), _tag("dDTipIDVen", TIPOS_ID_VENDEDOR.get(tid, "Cédula paraguaya")),
        _tag("dNumIDVen", "".join(ch for ch in str(v["ci"]) if ch.isalnum())),
        _tag("dNomVen", v["nombre"]),
        _tag("dDirVen", dir_v), _tag("dNumCasVen", v.get("num_casa") or "0"),
        _tag("cDepVen", dep), _tag("dDesDepVen", DEPARTAMENTOS.get(dep, "")),
        _tag("cCiuVen", ciu), _tag("dDesCiuVen", ciu_d),
        _tag("dDirProv", dir_v),
        _tag("cDepProv", dep), _tag("dDesDepProv", DEPARTAMENTOS.get(dep, "")),
        _tag("cCiuProv", ciu), _tag("dDesCiuProv", ciu_d),
    )


MOTIVOS_REMISION = {"1": "Traslado por ventas", "2": "Traslado por consignación",
                    "3": "Exportación", "4": "Traslado por compra",
                    "5": "Importación", "6": "Traslado por devolución",
                    "7": "Traslado entre locales de la empresa",
                    "8": "Traslado de bienes por transformación",
                    "9": "Traslado de bienes por reparación", "10": "Traslado por emisor móvil",
                    "11": "Exhibición o demostración", "12": "Participación en ferias",
                    "13": "Traslado de encomienda", "14": "Decomiso", "99": "Otro"}
RESPONSABLES_REMISION = {"1": "Emisor de la factura", "2": "Poseedor de la factura y bienes",
                         "3": "Empresa transportista", "4": "Despachante de Aduanas",
                         "5": "Agente de transporte o intermediario"}


def _item_remision(it: dict) -> str:
    return _grupo(
        "gCamItem",
        _tag("dCodInt", it["codigo"]) if it.get("codigo") else "",
        _tag("dDesProSer", it["descripcion"]),
        _tag("cUniMed", 77), _tag("dDesUniMed", "UNI"),
        _tag("dCantProSer", _num(float(it.get("cantidad", 1)), 4)))


def _remision(emisor: dict, r: dict, fecha: str | None) -> str:
    """gCamNRE: motivo del traslado y responsable de la emisión."""
    mot = str(r.get("motivo") or "1")
    resp = str(r.get("responsable") or "1")
    return _grupo(
        "gCamNRE",
        _tag("iMotEmiNR", mot), _tag("dDesMotEmiNR", MOTIVOS_REMISION.get(mot, "Otro")),
        _tag("iRespEmiNR", resp),
        _tag("dDesRespEmiNR", RESPONSABLES_REMISION.get(resp, "Emisor de la factura")),
        _tag("dKmR", int(r["km"])) if r.get("km") else "",
        _tag("dFecEm", r.get("fecha_factura") or fecha or ""))


def _lugar(prefijo: str, l: dict, emisor: dict | None = None) -> str:
    """Dirección de salida (Sal) o de entrega (Ent) del traslado."""
    e = emisor or {}
    dep = str(l.get("departamento") or e.get("fe_departamento", ""))
    return _grupo(
        f"gCam{prefijo}",
        _tag(f"dDirLoc{prefijo}", l.get("direccion") or e.get("fe_direccion", "")),
        _tag(f"dNumCas{prefijo}", l.get("num_casa") or e.get("fe_num_casa") or "0"),
        _tag(f"cDep{prefijo}", dep), _tag(f"dDesDep{prefijo}", DEPARTAMENTOS.get(dep, "")),
        _tag(f"cCiu{prefijo}", l.get("ciudad") or e.get("fe_ciudad", "")),
        _tag(f"dDesCiu{prefijo}", l.get("ciudad_desc") or e.get("fe_ciudad_desc", "")))


def _transporte(emisor: dict, r: dict) -> str:
    """gTransp: modalidad, fechas, salida/entrega, vehículo y transportista."""
    t = r.get("transporte") or {}
    v = r.get("vehiculo") or {}
    c = r.get("transportista") or {}
    propio = str(t.get("tipo") or "1") == "1"
    ruc_t = str(c.get("ruc") or (f"{emisor['fe_ruc']}-{emisor['fe_dv']}" if propio else ""))
    base, _, dv = ruc_t.partition("-")
    return _grupo(
        "gTransp",
        _tag("iTipTrans", "1" if propio else "2"),
        _tag("dDesTipTrans", "Propio" if propio else "Tercero"),
        _tag("iModTrans", 1), _tag("dDesModTrans", "Terrestre"),
        _tag("iRespFlete", t.get("resp_flete") or 1),
        _tag("dIniTras", t.get("inicio") or r.get("fecha_inicio", "")),
        _tag("dFinTras", t.get("fin") or t.get("inicio") or r.get("fecha_inicio", "")),
        _lugar("Sal", r.get("salida") or {}, emisor),
        _lugar("Ent", r.get("entrega") or {}),
        _grupo("gVehTras",
               _tag("dTiVehTras", v.get("tipo") or "Camión"),
               _tag("dMarVeh", v.get("marca") or ""),
               _tag("dTipIdenVeh", 2), _tag("dNroIDVeh", v.get("chapa") or ""),
               _tag("dNroMatVeh", v.get("chapa") or "")),
        _grupo("gCamTrans",
               _tag("iNatTrans", 1 if base else 2),
               _tag("dNomTrans", c.get("nombre") or (emisor["fe_razon_social"] if propio else "")),
               _tag("dRucTrans", base) if base else "",
               _tag("dDVTrans", dv or (digito_verificador(base) if base else "")) if base else "",
               _tag("dNumIDChof", "".join(ch for ch in str(c.get("ci_chofer") or "") if ch.isalnum())),
               _tag("dNomChof", c.get("chofer") or ""),
               _tag("dDomFisc", c.get("domicilio") or emisor.get("fe_direccion", "")),
               _tag("dDirChof", c.get("direccion_chofer") or "")))


def validar_remision(r: dict | None) -> None:
    r = r or {}
    faltan = []
    if not (r.get("transporte") or {}).get("inicio") and not r.get("fecha_inicio"):
        faltan.append("fecha de inicio del traslado")
    if not (r.get("entrega") or {}).get("direccion"):
        faltan.append("dirección de entrega")
    if not (r.get("vehiculo") or {}).get("chapa"):
        faltan.append("chapa del vehículo")
    tr = r.get("transportista") or {}
    if not (tr.get("chofer") and tr.get("ci_chofer")):
        faltan.append("nombre y cédula del chofer")
    if faltan:
        raise ErrorFE("Para la nota de remisión falta: " + ", ".join(faltan))


def _condicion(de: dict, total: float) -> str:
    if de.get("plazo_dias"):
        return _grupo("gCamCond", _tag("iCondOpe", 2), _tag("dDCondOpe", "Crédito"),
                      _grupo("gPagCred", _tag("iCondCred", 1), _tag("dDCondCred", "Plazo"),
                             _tag("dPlazoCre", f"{int(de['plazo_dias'])} días")))
    return _grupo("gCamCond", _tag("iCondOpe", 1), _tag("dDCondOpe", "Contado"),
                  _grupo("gPaConEIni", _tag("iTiPago", 1), _tag("dDesTiPag", "Efectivo"),
                         _tag("dMonTiPag", _num(total, 4)), _tag("cMoneTiPag", "PYG"),
                         _tag("dDMoneTiPag", "Guarani")))


def _xml(emisor, de: dict, items: list[dict]) -> str:
    """XML del DE según el esquema siRecepDE v150 (factura y notas de crédito/débito,
    en guaraníes, precios con IVA incluido)."""
    tipo = int(de["tipo_de"])
    if tipo == 7:
        # nota de remisión: solo cantidades, sin valores ni IVA
        filas = tuple(_item_remision(it) for it in items)
        totales, total = "", 0
    else:
        filas, importes = zip(*(_item(it) for it in items))
        totales, total, _ = _totales(list(importes))
    tipo_tra = emisor.get("fe_tipo_transaccion") or "1"
    presencia = emisor.get("fe_presencia") or "1"
    tipo_emi = str(emisor["fe_tipo_emision"])

    especificos = ""
    if tipo == 1:
        especificos = _grupo("gCamFE", _tag("iIndPres", presencia),
                             _tag("dDesIndPres", PRESENCIAS.get(presencia, "Otro")))
    elif tipo == 4:
        especificos = _autofactura(emisor, de.get("vendedor") or {})
    elif tipo == 7:
        especificos = _remision(emisor, de.get("remision") or {}, de.get("fecha_emision"))
    elif tipo in (5, 6):
        cod, desc = MOTIVOS_NCDE.get((de.get("motivo") or "AJUSTE").upper(),
                                     MOTIVOS_NCDE["AJUSTE"])
        especificos = _grupo("gCamNCDE", _tag("iMotEmi", cod), _tag("dDesMotEmi", desc))
    condicion = _condicion(de, total) if tipo in (1, 4) else ""

    asociado = ""
    if de.get("cdc_asociado"):
        asociado = _grupo("gCamDEAsoc", _tag("iTipDocAso", 1),
                          _tag("dDesTipDocAso", "Electrónico"),
                          _tag("dCdCDERef", de["cdc_asociado"]))

    ope_com = "" if tipo == 7 else _grupo(
        "gOpeCom",
        *((_tag("iTipTra", tipo_tra),
           _tag("dDesTipTra", TIPOS_TRANSACCION.get(tipo_tra, "Venta de mercadería")))
          if tipo in (1, 4) else ()),
        _tag("iTImp", 1), _tag("dDesTImp", "IVA"),
        _tag("cMoneOpe", "PYG"), _tag("dDesMoneOpe", "Guarani"))

    de_xml = (
        f'<DE Id="{de["cdc"]}">'
        + _tag("dDVId", de["cdc"][-1])
        + _tag("dFecFirma", datetime.now().strftime("%Y-%m-%dT%H:%M:%S"))
        + _tag("dSisFact", 1)
        + _grupo("gOpeDE", _tag("iTipEmi", tipo_emi),
                 _tag("dDesTipEmi", TIPOS_EMISION.get(tipo_emi, "Normal")),
                 _tag("dCodSeg", de["codigo_seguridad"]))
        + _grupo("gTimb", _tag("iTiDE", tipo), _tag("dDesTiDE", TIPOS_DE[de["tipo_de"]]),
                 _tag("dNumTim", de["timbrado"]), _tag("dEst", de["establecimiento"]),
                 _tag("dPunExp", de["punto"]), _tag("dNumDoc", de["numero"]),
                 _tag("dFeIniT", emisor.get("fe_timbrado_inicio", "")))
        + _grupo("gDatGralOpe", _tag("dFeEmiDE", de["fecha_hora"]), ope_com,
                 _emisor(emisor), _receptor(de))
        + _grupo("gDtipDE", especificos, condicion, *filas,
                 _transporte(emisor, de.get("remision") or {}) if tipo == 7 else "")
        + totales
        + asociado
        + "</DE>"
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rDE xmlns="http://ekuatia.set.gov.py/sifen/xsd" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://ekuatia.set.gov.py/sifen/xsd siRecepDE_v150.xsd">'
        + _tag("dVerFor", 150) + de_xml + "</rDE>\n"
    )


# --------------------------------------------------------------- emisión
def emitir(con: sqlite3.Connection, *, items: list[dict], tipo_de: str = "01",
          fecha_emision: str | None = None, ruc_receptor: str | None = None,
          nombre_receptor: str | None = None, cartera_documento_id: int | None = None,
          codigo_seguridad: str | None = None, plazo_dias: int | None = None,
          cdc_asociado: str | None = None, motivo: str | None = None,
          vendedor: dict | None = None, remision: dict | None = None,
          usuario: str = "sistema", commit: bool = True) -> int:
    """Genera el DE. `plazo_dias` > 0 = venta a crédito; `cdc_asociado` y `motivo`
    son para las notas de crédito/débito (CDC de la factura que corrigen).

    Autofactura (`tipo_de="04"`): la emite el COMPRADOR cuando le compra a una
    persona física no obligada a dar comprobante. `vendedor` = {nombre, ci,
    direccion, tipo_id ('1' CI paraguaya, '2' pasaporte, '3' cédula extranjera,
    '4' carnet de residencia), naturaleza ('1' no contribuyente, '2' extranjero)}.
    El receptor del DE es el propio emisor."""
    if tipo_de == "04":
        if not (vendedor and vendedor.get("nombre") and vendedor.get("ci")):
            raise ErrorFE("La autofactura necesita el nombre y la cédula del vendedor")
        # la compra a un no contribuyente no tiene IVA: ítems exentos (iAfecIVA 3)
        for it in items:
            it["iva"] = 0
    if tipo_de == "07":
        # nota de remisión: respalda el traslado, sin valores (Manual Técnico v150)
        validar_remision(remision)
        for it in items:
            it.setdefault("precio_unitario", 0)
    if tipo_de not in TIPOS_DE:
        raise ErrorFE(f"Tipo de documento electrónico inválido: {tipo_de}")
    if not items:
        raise ErrorFE("El documento electrónico necesita al menos un ítem")
    emisor = emisor_config(con)
    if cargar_certificado() is not None:
        # con certificado el DE va a la SET: mejor fallar acá que en el envío
        validar_para_sifen(emisor, tipo_de, cdc_asociado)
    est, punto = emisor["fe_establecimiento"], emisor["fe_punto"]
    fecha_emision = fecha_emision or date.today().isoformat()
    fecha_hora = f"{fecha_emision}T{datetime.now():%H:%M:%S}"
    codigo_seguridad = codigo_seguridad or f"{secrets.randbelow(10**9):09d}"

    for it in items:
        it.setdefault("iva", config.get_float(con, "py_iva_general", 0.10))
        it.setdefault("cantidad", 1)
        it["cantidad"] = float(it["cantidad"])
        it["precio_unitario"] = float(it["precio_unitario"])

    total = (0 if tipo_de == "07" else
             round(sum(round(it["cantidad"] * it["precio_unitario"], 2) for it in items), 2))

    # bajo concurrencia (dos DE emitiéndose casi al mismo tiempo) dos
    # transacciones pueden calcular el mismo "próximo número" antes de que
    # cualquiera confirme; el índice único ix_de_numero hace que la que
    # pierde la carrera falle en el INSERT en vez de emitir un DE duplicado
    # -- acá se reintenta con el siguiente número en vez de propagarle a
    # quien llama una excepción cruda de la base.
    for intento in range(5):
        numero = proximo_numero(con, tipo_de, est, punto)
        cdc = generar_cdc(tipo_de, emisor["fe_ruc"], emisor["fe_dv"], est, punto, numero,
                          emisor["fe_tipo_contribuyente"], fecha_emision,
                          emisor["fe_tipo_emision"], codigo_seguridad)
        de = {"tipo_de": tipo_de, "establecimiento": est, "punto": punto, "numero": numero,
              "timbrado": emisor["fe_timbrado"], "fecha_emision": fecha_emision,
              "ruc_receptor": ruc_receptor, "nombre_receptor": nombre_receptor,
              "cdc": cdc, "codigo_seguridad": codigo_seguridad, "fecha_hora": fecha_hora,
              "plazo_dias": plazo_dias, "cdc_asociado": cdc_asociado, "motivo": motivo,
              "vendedor": vendedor, "remision": remision}
        if tipo_de == "04":
            # en la autofactura el receptor es el propio comprador (el emisor)
            de["ruc_receptor"] = f"{emisor['fe_ruc']}-{emisor['fe_dv']}"
            de["nombre_receptor"] = emisor["fe_razon_social"]
        xml = _xml(emisor, de, items)
        try:
            cur = con.execute(
                "INSERT INTO documento_electronico (tipo_de, cartera_documento_id, establecimiento, "
                "punto, numero, timbrado, fecha_emision, ruc_receptor, nombre_receptor, total, "
                "codigo_seguridad, cdc, xml) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (tipo_de, cartera_documento_id, est, punto, numero, emisor["fe_timbrado"],
                 fecha_emision, de["ruc_receptor"], de["nombre_receptor"], total,
                 codigo_seguridad, cdc, xml),
            )
            break
        except sqlite3.IntegrityError as ex:
            if not commit:
                # dentro de la transacción de otro (factura, nota): un rollback
                # acá se llevaba también su trabajo y el reintento dejaba el DE
                # suelto. Se avisa y el que llama revierte todo junto.
                raise ErrorFE(f"Numeración del DE ocupada por otra emisión simultánea; "
                              f"reintentá: {ex}") from ex
            con.rollback()
            if intento == 4:
                raise ErrorFE(
                    f"No se pudo emitir el DE tras varios intentos (numeración simultánea): {ex}") from ex
    auditar(con, "emitir", "documento_electronico", cur.lastrowid, cdc, usuario)
    if commit:
        con.commit()
    return cur.lastrowid


def emitir_desde_documento(con: sqlite3.Connection, cartera_documento_id: int, *,
                           items: list[dict] | None = None, tipo_de: str = "01",
                           usuario: str = "sistema", commit: bool = True) -> int:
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
    plazo = (date.fromisoformat(str(d["vencimiento"])[:10])
             - date.fromisoformat(str(d["fecha"])[:10])).days
    return emitir(con, items=items, tipo_de=tipo_de, fecha_emision=d["fecha"],
                  ruc_receptor=d["tercero_nif"], nombre_receptor=d["tercero_nombre"],
                  cartera_documento_id=cartera_documento_id,
                  plazo_dias=plazo if plazo > 0 else None, usuario=usuario, commit=commit)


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

    def enviar_evento(self, xml_evento: str) -> dict:
        return {"estado": "APROBADO", "protocolo": None,
                "mensaje": "Evento registrado localmente (sin envío real a la SET)"}

    def consultar(self, cdc: str) -> dict:
        return {"encontrado": False, "codigo": None,
                "mensaje": "Modo simulado: no hay a quién consultar"}


# WSDL de los web services de SIFEN (síncronos).
SIFEN_WS = {
    "test": "https://sifen-test.set.gov.py/de/ws/sync/recibe.wsdl",
    "produccion": "https://sifen.set.gov.py/de/ws/sync/recibe.wsdl",
}
SIFEN_WS_EVENTOS = {
    "test": "https://sifen-test.set.gov.py/de/ws/eventos/evento.wsdl",
    "produccion": "https://sifen.set.gov.py/de/ws/eventos/evento.wsdl",
}
SIFEN_WS_CONSULTA = {
    "test": "https://sifen-test.set.gov.py/de/ws/consultas/consulta.wsdl",
    "produccion": "https://sifen.set.gov.py/de/ws/consultas/consulta.wsdl",
}
# Plazo para cancelar una factura electrónica aprobada; después, nota de crédito
# (Guía técnica SIFEN 2026, sección 3.2)
PLAZO_CANCELACION_FE_HORAS = 48
# Respuestas de la consulta de DE por CDC (siConsDE)
CONS_ENCONTRADO = "0422"
CONS_NO_EXISTE = "0420"
# Rechazo del envío porque la SET ya tiene un DE con ese CDC
RES_CDC_DUPLICADO = "1001"


DS_NS = "http://www.w3.org/2000/09/xmldsig#"
SIFEN_NS = "http://ekuatia.set.gov.py/sifen/xsd"


def cargar_certificado(p12: bytes | None = None, clave: str | None = None) -> tuple[str, str] | None:
    """Certificado del emisor como (cert_pem, key_pem), o None si no hay ninguno cargado.

    Sin argumentos lo toma del entorno: `ARANDUKA_FE_CERT_P12` (ruta al .p12 o
    su contenido en base64) y `ARANDUKA_FE_CERT_PASS` (contraseña). Va en
    variables de entorno y no en la base para que la clave privada no quede en
    los backups.
    """
    if p12 is None:
        fuente = (os.environ.get("ARANDUKA_FE_CERT_P12", "")
                  or os.environ.get("SIFEN_P12_PATH", "")).strip()
        if not fuente:
            return None
        if os.path.isfile(fuente):
            with open(fuente, "rb") as f:
                p12 = f.read()
        else:
            try:
                p12 = base64.b64decode(fuente, validate=True)
            except ValueError as ex:
                raise ErrorFE("ARANDUKA_FE_CERT_P12 no es una ruta existente ni base64 válido") from ex
        clave = os.environ.get("ARANDUKA_FE_CERT_PASS") or os.environ.get("SIFEN_P12_PASSWORD")
    from cryptography.hazmat.primitives.serialization import (Encoding, NoEncryption,
                                                              PrivateFormat, pkcs12)
    try:
        key, cert, _ = pkcs12.load_key_and_certificates(p12, clave.encode() if clave else None)
    except ValueError as ex:
        raise ErrorFE("No se pudo abrir el certificado (.p12): contraseña incorrecta "
                      "o archivo dañado") from ex
    if key is None or cert is None:
        raise ErrorFE("El .p12 no trae la clave privada y el certificado del emisor")
    return (cert.public_bytes(Encoding.PEM).decode(),
            key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode())


def estado_certificado() -> dict:
    """Si hay certificado cargado, a nombre de quién y hasta cuándo vale (sin exponer la clave)."""
    try:
        cert = cargar_certificado()
    except ErrorFE as ex:
        return {"cargado": False, "error": str(ex)}
    if cert is None:
        return {"cargado": False}
    from cryptography import x509
    c = x509.load_pem_x509_certificate(cert[0].encode())
    return {"cargado": True, "titular": c.subject.rfc4514_string(),
            "vence": c.not_valid_after_utc.date().isoformat()}


def firmar_xades(xml: str, cert_pem: str, key_pem: str, key_pass: str | None = None) -> str:
    """Firma el nodo <DE> como pide el Manual Técnico de SIFEN (v150).

    XMLDSig enveloped dentro de <rDE>, a continuación de <DE>: RSA-SHA256,
    digest SHA-256, canonicalización exclusiva, referencia `#<CDC>` y el
    certificado en <KeyInfo>. Una firma anterior se reemplaza.
    """
    try:
        from lxml import etree
        from signxml import XMLSigner, methods
    except ImportError as ex:  # pragma: no cover
        raise ErrorFE("Falta la librería de firma: pip install signxml") from ex
    raiz = etree.fromstring(xml.encode("utf-8"))
    de = raiz.find(f"{{{SIFEN_NS}}}DE")
    if de is None or not de.get("Id"):
        raise ErrorFE("El XML no tiene el nodo <DE Id=...> a firmar")
    for vieja in raiz.findall(f"{{{DS_NS}}}Signature"):
        raiz.remove(vieja)
    signer = XMLSigner(method=methods.enveloped, signature_algorithm="rsa-sha256",
                       digest_algorithm="sha256",
                       c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#")
    signer.namespaces = {None: DS_NS}   # SIFEN usa <Signature xmlns="..."> sin prefijo
    firmado = signer.sign(raiz, key=key_pem.encode(), cert=cert_pem,
                          passphrase=key_pass.encode() if key_pass else None,
                          reference_uri="#" + de.get("Id"), id_attribute="Id")
    return etree.tostring(firmado, xml_declaration=True, encoding="UTF-8").decode("utf-8")


def digest_de(xml: str) -> str:
    """DigestValue (base64) de la firma del DE, o "" si no está firmado."""
    m = re.search(r"<(?:\w+:)?DigestValue>([^<]+)</(?:\w+:)?DigestValue>", xml or "")
    return m.group(1).strip() if m else ""


def _sin_qr(xml: str) -> str:
    return re.sub(r"\s*<gCamFuFD>.*?</gCamFuFD>", "", xml, flags=re.S)


def _con_qr(xml: str, url: str) -> str:
    # gCamFuFD va después de la firma: queda fuera de lo firmado (como pide SIFEN)
    nodo = f"<gCamFuFD><dCarQR>{html.escape(url, quote=False)}</dCarQR></gCamFuFD>"
    i = xml.rfind("</rDE>")
    if i < 0:
        raise ErrorFE("El XML no tiene el nodo <rDE>")
    return xml[:i] + nodo + xml[i:]


def firmar(con: sqlite3.Connection, de_id: int, certificado: tuple[str, str] | None = None,
           usuario: str = "sistema", commit: bool = True) -> dict:
    """Firma el DE con el certificado del emisor y le agrega el QR definitivo."""
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    if de is None:
        raise ErrorFE(f"DE {de_id} no existe")
    if de["estado"] not in ("GENERADO", "FIRMADO", "RECHAZADO"):
        raise ErrorFE(f"El DE está en estado {de['estado']}, no se puede firmar")
    if "<dVerFor>" not in de["xml"]:
        raise ErrorFE("Este DE se generó con el formato anterior (incompleto para la SET): "
                      "emití uno nuevo para poder firmarlo")
    certificado = certificado or cargar_certificado()
    if certificado is None:
        raise ErrorFE("Para firmar falta el certificado digital del emisor: cargá el .p12 en "
                      "ARANDUKA_FE_CERT_P12 y su contraseña en ARANDUKA_FE_CERT_PASS.")
    firmado = firmar_xades(_sin_qr(de["xml"]), *certificado)
    con.execute("UPDATE documento_electronico SET xml = ?, estado = 'FIRMADO' WHERE id = ?",
                (firmado, de_id))
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    qr = qr_data(con, de)
    con.execute("UPDATE documento_electronico SET xml = ? WHERE id = ?",
                (_con_qr(firmado, qr["url"]), de_id))
    auditar(con, "firmar", "documento_electronico", de_id, de["cdc"], usuario)
    if commit:
        con.commit()
    return {"de_id": de_id, "estado": "FIRMADO", "digest": digest_de(firmado), "qr": qr["url"]}


class TransmisorSIFEN(Transmisor):
    """Envío real al web service síncrono `siRecepDE` de SIFEN.

    El DE tiene que estar firmado (`transmitir` lo firma solo). El POST va con
    TLS mutuo usando el mismo certificado del emisor.
    """

    def __init__(self, ambiente: str = "test", cert_p12: bytes | None = None,
                 p12_pass: str | None = None, certificado: tuple[str, str] | None = None,
                 timeout: int = 60):
        self.ambiente = ambiente if ambiente in SIFEN_WS else "test"
        self.wsdl = SIFEN_WS[self.ambiente]
        self.certificado = certificado or cargar_certificado(cert_p12, p12_pass)
        self.timeout = timeout

    def _sobre(self, xml_firmado: str, d_id: int = 1) -> str:
        rde = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", xml_firmado)
        return (
            '<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope">'
            '<soap:Header/><soap:Body>'
            f'<rEnviDe xmlns="{SIFEN_NS}"><dId>{int(d_id)}</dId>'
            f'<xDE>{rde}</xDE></rEnviDe>'
            '</soap:Body></soap:Envelope>')

    def _post(self, sobre: str, url: str | None = None) -> str:
        import ssl
        import tempfile
        import urllib.error
        import urllib.request
        cert_pem, key_pem = self.certificado
        archivos = []
        try:
            for contenido in (cert_pem, key_pem):
                f = tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False)
                f.write(contenido)
                f.close()
                archivos.append(f.name)
            ctx = ssl.create_default_context()
            ctx.load_cert_chain(archivos[0], archivos[1])
            req = urllib.request.Request(
                url or self.wsdl, data=sobre.encode("utf-8"), method="POST",
                headers={"Content-Type": "application/xml; charset=utf-8"})
            with urllib.request.urlopen(req, context=ctx, timeout=self.timeout) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as ex:
            cuerpo = ex.read().decode("utf-8", "replace")
            if "dEstRes" in cuerpo or "dCodRes" in cuerpo:   # SIFEN a veces responde con HTTP 400/500
                return cuerpo
            if ex.code >= 500:      # servidor caído o saturado: no se sabe si lo procesó
                raise ErrorConexionSIFEN(f"SIFEN respondió HTTP {ex.code}: {cuerpo[:300]}") from ex
            raise ErrorFE(f"SIFEN respondió HTTP {ex.code}: {cuerpo[:300]}") from ex
        except (urllib.error.URLError, OSError) as ex:
            raise ErrorConexionSIFEN(f"No se pudo conectar con SIFEN ({url or self.wsdl}): {ex}") from ex
        finally:
            for a in archivos:
                os.unlink(a)

    @staticmethod
    def interpretar(respuesta: str) -> dict:
        def campo(nombre):
            m = re.search(rf"<(?:\w+:)?{nombre}>([^<]*)</(?:\w+:)?{nombre}>", respuesta)
            return html.unescape(m.group(1).strip()) if m else None
        est = campo("dEstRes")
        if est is None:
            raise ErrorFE(f"Respuesta inesperada de SIFEN: {respuesta[:300]}")
        return {"estado": "APROBADO" if est.lower().startswith("aprobado") else "RECHAZADO",
                "estado_sifen": est, "protocolo": campo("dProtAut"),
                "codigo": campo("dCodRes"), "mensaje": campo("dMsgRes")}

    def enviar(self, de: sqlite3.Row) -> dict:
        if not self.certificado:
            raise ErrorFE(
                "Para transmitir a SIFEN falta el certificado digital del emisor: cargá el "
                "archivo .p12 en ARANDUKA_FE_CERT_P12 y su contraseña en ARANDUKA_FE_CERT_PASS.")
        if not digest_de(de["xml"]):
            raise ErrorFE("El DE no está firmado: firmalo antes de transmitir")
        return self.interpretar(self._post(self._sobre(de["xml"], de["id"])))

    def enviar_evento(self, xml_evento: str) -> dict:
        """Firma el evento (cancelación, inutilización) y lo envía a `siRecepEvento`."""
        if not self.certificado:
            raise ErrorFE("Para enviar el evento a SIFEN falta el certificado digital del emisor.")
        firmado = firmar_evento(xml_evento, *self.certificado)
        cuerpo = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", firmado)
        sobre = ('<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope">'
                 '<soap:Header/><soap:Body>'
                 f'<rEnviEventoDe xmlns="{SIFEN_NS}"><dId>1</dId>'
                 f'<dEvReg>{cuerpo}</dEvReg></rEnviEventoDe>'
                 '</soap:Body></soap:Envelope>')
        resp = self.interpretar(self._post(sobre, SIFEN_WS_EVENTOS[self.ambiente]))
        resp["xml_firmado"] = firmado
        return resp

    def consultar(self, cdc: str) -> dict:
        """Pregunta a la SET si tiene el DE con ese CDC (`siConsDE`).

        Formato tomado de la librería de referencia facturacionelectronicapy-setapi
        (no se pudo probar contra la SET desde el entorno de desarrollo): la
        respuesta trae `dCodRes` 0422 si lo encontró (con el DE y su protocolo
        en `xContenDE`) o 0420 si no existe o fue rechazado."""
        if not self.certificado:
            raise ErrorFE("Para consultar a SIFEN falta el certificado digital del emisor.")
        sobre = ('<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope">'
                 '<soap:Header/><soap:Body>'
                 f'<rEnviConsDeRequest xmlns="{SIFEN_NS}"><dId>1</dId>'
                 f'<dCDC>{html.escape(cdc)}</dCDC></rEnviConsDeRequest>'
                 '</soap:Body></soap:Envelope>')
        resp = self._post(sobre, SIFEN_WS_CONSULTA[self.ambiente])

        def campo(nombre, texto):
            m = re.search(rf"<(?:\w+:)?{nombre}>([^<]*)</(?:\w+:)?{nombre}>", texto)
            return html.unescape(m.group(1).strip()) if m else None
        codigo = campo("dCodRes", resp)
        if codigo is None:
            raise ErrorFE(f"Respuesta inesperada de SIFEN a la consulta: {resp[:300]}")
        contenido = html.unescape(campo("xContenDE", resp) or "")
        return {"encontrado": codigo == CONS_ENCONTRADO, "codigo": codigo,
                "mensaje": campo("dMsgRes", resp),
                "protocolo": campo("dProtAut", contenido) if contenido else None}


def transmisor_por_defecto(con: sqlite3.Connection) -> Transmisor:
    """SIFEN real si hay certificado cargado; si no, el simulado de siempre."""
    certificado = cargar_certificado()
    if certificado is None:
        return TransmisorSimulado()
    return TransmisorSIFEN(ambiente_sifen(con),
                           certificado=certificado)


def _guardar_resultado(con, de_id, estado, resp, usuario, accion="transmitir"):
    import json
    con.execute("UPDATE documento_electronico SET estado = ?, respuesta = ? WHERE id = ?",
                (estado, json.dumps(resp, ensure_ascii=False), de_id))
    if estado == "APROBADO":
        con.execute("UPDATE documento_electronico SET aprobado_en = ? WHERE id = ? "
                    "AND aprobado_en IS NULL",
                    (datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), de_id))
    auditar(con, accion, "documento_electronico", de_id, estado, usuario)


def _respuesta(de) -> dict:
    import json
    try:
        r = json.loads(de["respuesta"] or "{}")
        return r if isinstance(r, dict) else {}
    except ValueError:
        return {}


def _aprobado_por_consulta(cons: dict) -> dict:
    return {"estado": "APROBADO", "protocolo": cons.get("protocolo"),
            "codigo": cons.get("codigo"),
            "mensaje": "Aprobado (la SET ya lo tenía; confirmado por consulta del CDC)"}


def transmitir(con: sqlite3.Connection, de_id: int, transmisor: Transmisor | None = None,
               usuario: str = "sistema", commit: bool = True) -> dict:
    """Firma (si hace falta) y envía el DE a la SET.

    Si la SET no contesta, el DE queda FIRMADO y marcado pendiente (con la
    misma firma) y se lanza DEPendiente: no se pierde nada y se reintenta con
    reintentar_pendientes(). Antes de reenviar un DE que ya se intentó, se
    consulta su CDC: si el primer envío había llegado, la SET lo tiene
    aprobado y reenviarlo daría "CDC duplicado"."""
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    if de is None:
        raise ErrorFE(f"DE {de_id} no existe")
    if de["estado"] not in ("GENERADO", "FIRMADO", "RECHAZADO"):
        raise ErrorFE(f"El DE está en estado {de['estado']}, no se puede transmitir")
    transmisor = transmisor or transmisor_por_defecto(con)
    real = isinstance(transmisor, TransmisorSIFEN)
    previo = _respuesta(de)
    try:
        if real and previo.get("pendiente"):
            cons = transmisor.consultar(de["cdc"])
            if cons["encontrado"]:
                resp = _aprobado_por_consulta(cons)
                _guardar_resultado(con, de_id, "APROBADO", resp, usuario)
                if commit:
                    con.commit()
                return {"de_id": de_id, "estado": "APROBADO", "respuesta": resp}
        if real and transmisor.certificado and not digest_de(de["xml"]):
            firmar(con, de_id, transmisor.certificado, usuario=usuario, commit=False)
            de = con.execute("SELECT * FROM documento_electronico WHERE id = ?",
                             (de_id,)).fetchone()
        resp = transmisor.enviar(de)
        if real and resp.get("estado") != "APROBADO" and (
                resp.get("codigo") == RES_CDC_DUPLICADO
                or "duplicad" in (resp.get("mensaje") or "").lower()):
            cons = transmisor.consultar(de["cdc"])
            if cons["encontrado"]:
                resp = _aprobado_por_consulta(cons)
    except ErrorConexionSIFEN as ex:
        # la firma se conserva: si el envío llegó, la SET tiene ESTA firma
        pend = {"pendiente": True, "error": str(ex),
                "intentos": int(previo.get("intentos") or 0) + 1,
                "primer_intento": previo.get("primer_intento")
                or datetime.now().isoformat(timespec="seconds"),
                "ultimo_intento": datetime.now().isoformat(timespec="seconds")}
        estado = "FIRMADO" if digest_de(de["xml"]) else de["estado"]
        _guardar_resultado(con, de_id, estado, pend, usuario, "transmitir_pendiente")
        if commit:
            con.commit()
        raise DEPendiente("La SET no respondió: el DE quedó firmado y pendiente de envío. "
                          "Se reintenta solo (o con «Reenviar pendientes»).") from ex
    except Exception:
        if commit:
            con.rollback()
        raise
    estado = "APROBADO" if resp.get("estado") == "APROBADO" else "RECHAZADO"
    _guardar_resultado(con, de_id, estado, resp, usuario)
    if commit:
        con.commit()
    return {"de_id": de_id, "estado": estado, "respuesta": resp}


def pendientes(con: sqlite3.Connection) -> list[dict]:
    """DE que no se pudieron enviar porque la SET no respondió."""
    out = []
    for de in con.execute(
            "SELECT * FROM documento_electronico WHERE estado IN ('GENERADO','FIRMADO') "
            "ORDER BY id"):
        r = _respuesta(de)
        if r.get("pendiente"):
            out.append({"id": de["id"], "cdc": de["cdc"], "numero": de["numero"],
                        "total": de["total"], "intentos": r.get("intentos"),
                        "primer_intento": r.get("primer_intento"),
                        "ultimo_intento": r.get("ultimo_intento"), "error": r.get("error")})
    return out


def reintentar_pendientes(con: sqlite3.Connection, transmisor: Transmisor | None = None,
                          usuario: str = "sistema") -> dict:
    """Vuelve a mandar los DE pendientes, cada uno por separado: un error
    puntual no frena a los demás. La SET exige transmitir dentro de las 72 h
    de la firma; pasado ese plazo puede rechazarlo por extemporáneo."""
    transmisor = transmisor or transmisor_por_defecto(con)
    res = {"aprobados": 0, "rechazados": 0, "siguen_pendientes": 0, "errores": [], "detalle": []}
    if not isinstance(transmisor, TransmisorSIFEN):
        # sin certificado no hay envío real: el simulado los "aprobaría" sin
        # que la SET los haya recibido
        res["motivo"] = "Sin certificado cargado: no se reintenta"
        return res
    for p in pendientes(con):
        try:
            r = transmitir(con, p["id"], transmisor, usuario=usuario)
            clave = "aprobados" if r["estado"] == "APROBADO" else "rechazados"
            res[clave] += 1
            res["detalle"].append({"id": p["id"], "estado": r["estado"]})
        except DEPendiente:
            res["siguen_pendientes"] += 1
            res["detalle"].append({"id": p["id"], "estado": "PENDIENTE"})
        except ErrorFE as ex:
            res["errores"].append({"id": p["id"], "error": str(ex)})
    return res


def consultar(con: sqlite3.Connection, de_id: int, transmisor: Transmisor | None = None,
              usuario: str = "sistema") -> dict:
    """Consulta el CDC en la SET y, si está aprobado allá, lo marca aprobado acá."""
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    if de is None:
        raise ErrorFE(f"DE {de_id} no existe")
    transmisor = transmisor or transmisor_por_defecto(con)
    cons = transmisor.consultar(de["cdc"])
    if cons["encontrado"] and de["estado"] in ("GENERADO", "FIRMADO", "RECHAZADO"):
        _guardar_resultado(con, de_id, "APROBADO", _aprobado_por_consulta(cons), usuario,
                           "consultar")
        con.commit()
    return {"de_id": de_id, **cons}


def enviar_evento_registrado(con: sqlite3.Connection, transmisor, tipo: str, referencia: str,
                             xml: str) -> dict:
    """Envía un evento a siRecepEvento y deja registro: el XML enviado (firmado si
    hubo certificado), el código de respuesta (0600 = registrado) y el protocolo
    de autorización (dProtAut)."""
    import json
    t = transmisor or transmisor_por_defecto(con)
    resp = t.enviar_evento(xml)
    con.execute(
        "INSERT INTO evento_sifen (tipo, referencia, xml, estado, codigo, protocolo, respuesta) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (tipo, referencia, resp.pop("xml_firmado", None) or xml, resp.get("estado"),
         resp.get("codigo"), resp.get("protocolo"), json.dumps(resp, ensure_ascii=False)))
    return resp


def eventos_enviados(con: sqlite3.Connection, referencia: str | None = None) -> list[dict]:
    sql = ("SELECT id, tipo, referencia, estado, codigo, protocolo, creado_en "
           "FROM evento_sifen")
    p: list = []
    if referencia:
        sql += " WHERE referencia = ?"
        p.append(referencia)
    return [dict(r) for r in con.execute(sql + " ORDER BY id DESC", p).fetchall()]


def _registrar_evento(con, tabla_id, accion, detalle, resp, usuario):
    import json
    auditar(con, accion, "documento_electronico", tabla_id,
            f"{detalle} · {json.dumps(resp, ensure_ascii=False)}", usuario)


def cancelar(con: sqlite3.Connection, de_id: int, motivo: str,
             transmisor: Transmisor | None = None, usuario: str = "sistema") -> dict:
    """Cancela un DE aprobado. Con certificado, el evento va a la SET y el DE solo
    queda CANCELADO si la SET lo aprueba (la SET acepta cancelar dentro de su plazo)."""
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    if de is None:
        raise ErrorFE(f"DE {de_id} no existe")
    if de["estado"] != "APROBADO":
        raise ErrorFE("Solo se cancela un DE aprobado")
    if de["tipo_de"] == "01" and de["aprobado_en"]:
        horas = (datetime.now() - datetime.fromisoformat(de["aprobado_en"])).total_seconds() / 3600
        if horas > PLAZO_CANCELACION_FE_HORAS:
            raise ErrorFE(
                f"Pasaron más de {PLAZO_CANCELACION_FE_HORAS} horas desde que la SET aprobó la "
                "factura: ya no se cancela, corresponde emitir una nota de crédito")
    resp = enviar_evento_registrado(con, transmisor, "CANCELACION", de["cdc"],
                                    evento_cancelacion(de["cdc"], motivo))
    if resp.get("estado") != "APROBADO":
        _registrar_evento(con, de_id, "cancelar_rechazado", motivo, resp, usuario)
        con.commit()
        raise ErrorFE(f"La SET rechazó la cancelación: {resp.get('mensaje') or resp}")
    import json
    con.execute("UPDATE documento_electronico SET estado = 'CANCELADO', respuesta = ? WHERE id = ?",
                (json.dumps({"cancelacion": resp, "motivo": motivo}, ensure_ascii=False), de_id))
    _registrar_evento(con, de_id, "cancelar", motivo, resp, usuario)
    con.commit()
    return {"de_id": de_id, "estado": "CANCELADO", "respuesta": resp}


def inutilizar(con: sqlite3.Connection, tipo_de: str, desde: int, hasta: int, motivo: str,
               transmisor: Transmisor | None = None, usuario: str = "sistema") -> dict:
    """Inutiliza un rango de números del timbrado vigente (saltos de numeración o DE
    rechazados que no se van a reenviar). Los DE de ese rango que nunca se aprobaron
    pasan a INUTILIZADO."""
    if tipo_de not in TIPOS_DE:
        raise ErrorFE(f"Tipo de documento electrónico inválido: {tipo_de}")
    desde, hasta = int(desde), int(hasta)
    if not 1 <= desde <= hasta:
        raise ErrorFE("Rango de numeración inválido")
    emisor = emisor_config(con)
    est, punto = emisor["fe_establecimiento"], emisor["fe_punto"]
    filas = con.execute(
        "SELECT id, numero, estado FROM documento_electronico WHERE tipo_de = ? "
        "AND establecimiento = ? AND punto = ? AND timbrado = ?",
        (tipo_de, est, punto, emisor["fe_timbrado"])).fetchall()
    en_rango = [f for f in filas if desde <= int(f["numero"]) <= hasta]
    usados = [f["numero"] for f in en_rango if f["estado"] not in ("GENERADO", "RECHAZADO")]
    if usados:
        raise ErrorFE("No se puede inutilizar: estos números ya tienen un DE "
                      f"aprobado, firmado o cancelado: {', '.join(usados)}")
    resp = enviar_evento_registrado(
        con, transmisor, "INUTILIZACION", f"{tipo_de} {est}-{punto} {desde}-{hasta}",
        evento_inutilizacion(emisor["fe_timbrado"], est, punto, desde, hasta, tipo_de, motivo))
    if resp.get("estado") != "APROBADO":
        raise ErrorFE(f"La SET rechazó la inutilización: {resp.get('mensaje') or resp}")
    for f in en_rango:
        con.execute("UPDATE documento_electronico SET estado = 'INUTILIZADO' WHERE id = ?",
                    (f["id"],))
        _registrar_evento(con, f["id"], "inutilizar", motivo, resp, usuario)
    if not en_rango:
        auditar(con, "inutilizar", "documento_electronico", None,
                f"{tipo_de} {est}-{punto} {desde}-{hasta}: {motivo}", usuario)
    con.commit()
    out = {"tipo_de": tipo_de, "desde": desde, "hasta": hasta,
           "inutilizados": [f["id"] for f in en_rango], "respuesta": resp}
    aviso = aviso_plazo_inutilizacion(
        [con.execute("SELECT fecha_emision FROM documento_electronico WHERE id = ?",
                     (f["id"],)).fetchone()["fecha_emision"] for f in en_rango])
    if aviso:
        out["aviso"] = aviso
    return out


# Guía técnica SIFEN (dic. 2026), 3.2: la inutilización de un salto de numeración
# se informa dentro de los primeros 15 días del mes siguiente.
DIA_LIMITE_INUTILIZACION = 15


def aviso_plazo_inutilizacion(fechas: list[str], hoy: date | None = None) -> str | None:
    """Aviso si se inutiliza fuera de plazo: hasta el día 15 del mes siguiente al
    del salto de numeración (se toma la fecha más vieja del rango)."""
    hoy = hoy or date.today()
    fechas = [f for f in fechas if f]
    if not fechas:
        return None
    a, m = int(min(fechas)[:4]), int(min(fechas)[5:7])
    a, m = (a + 1, 1) if m == 12 else (a, m + 1)
    limite = date(a, m, DIA_LIMITE_INUTILIZACION)
    if hoy > limite:
        return (f"Fuera de plazo: la inutilización de ese salto se debía informar hasta el "
                f"{limite.isoformat()} (día {DIA_LIMITE_INUTILIZACION} del mes siguiente).")
    return None


# --------------------------------------------------------------- QR (Manual Técnico SIFEN)
def _hex(s) -> str:
    return str(s).encode("utf-8").hex()


def qr_data(con: sqlite3.Connection, de: sqlite3.Row, *, digest_value: str = "") -> dict:
    """Arma la URL del QR para el KuDE según el Manual Técnico de SIFEN.

    El `DigestValue` sale de la firma del DE (`firmar`); mientras no esté
    firmado queda vacío y el QR es provisional.
    """
    if not digest_value and "xml" in de.keys():
        digest_value = digest_de(de["xml"])
    id_csc = (config.get(con, "fe_id_csc", "") or os.environ.get("SIFEN_CSC_ID", "")
              or "0001")
    csc = config.get(con, "fe_csc", "") or os.environ.get("SIFEN_CSC_TOKEN", "") or ""
    xml = de["xml"] if "xml" in de.keys() else ""

    def campo(nombre, defecto=""):
        m = re.search(rf"<{nombre}>([^<]*)</{nombre}>", xml)
        return m.group(1) if m else defecto

    # los valores van tal cual están en el XML (Manual Técnico, sección del QR)
    pares = [
        ("nVersion", "150"),
        ("Id", de["cdc"]),
        ("dFeEmiDE", _hex(campo("dFeEmiDE", de["fecha_emision"]))),
    ]
    ruc_rec = campo("dRucRec") or (str(de["ruc_receptor"]).split("-")[0]
                                   if de["ruc_receptor"] else "")
    pares.append(("dRucRec", ruc_rec) if ruc_rec else ("dNumIDRec", campo("dNumIDRec", "0")))
    pares += [
        ("dTotGralOpe", campo("dTotGralOpe", _num(de["total"]))),
        ("dTotIVA", campo("dTotIVA", "0")),
        ("cItems", str(xml.count("<gCamItem>") or 1)),
        ("DigestValue", _hex(digest_value) if digest_value else ""),
        ("IdCSC", id_csc),
    ]
    query = "&".join(f"{k}={v}" for k, v in pares)
    hash_qr = hashlib.sha256((query + csc).encode("utf-8")).hexdigest()
    base = QR_BASE_TEST if ambiente_sifen(con) != "produccion" else QR_BASE
    url = f"{base}?{query}&cHashQR={hash_qr}"
    return {"url": url, "hash_qr": hash_qr, "firmado": bool(digest_value),
            "csc_configurado": bool(csc)}


def qr_svg(datos_url: str, escala: int = 4) -> str:
    """SVG del código QR (usa `segno`, Python puro)."""
    try:
        import segno
    except ImportError:  # pragma: no cover
        return ""
    import io
    buf = io.BytesIO()
    segno.make(datos_url, error="m").save(buf, kind="svg", scale=escala, border=2, xmldecl=False)
    return buf.getvalue().decode("utf-8")


# --------------------------------------------------------------- eventos (rGesEve)
def _evento_xml(grupo: str) -> str:
    """gGroupGesEve del esquema siRecepEvento_v150 con un solo evento (rEve Id=1)."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<gGroupGesEve xmlns="{SIFEN_NS}" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'xsi:schemaLocation="{SIFEN_NS} siRecepEvento_v150.xsd">'
        '<rGesEve><rEve Id="1">'
        + _tag("dFecFirma", datetime.now().strftime("%Y-%m-%dT%H:%M:%S"))
        + _tag("dVerFor", 150)
        + _grupo("gGroupTiEvt", grupo)
        + '</rEve></rGesEve></gGroupGesEve>\n'
    )


def _motivo_evento(motivo: str) -> str:
    motivo = (motivo or "").strip()
    if not 5 <= len(motivo) <= 500:
        raise ErrorFE("El motivo del evento tiene que tener entre 5 y 500 caracteres")
    return motivo


def evento_cancelacion(cdc: str, motivo: str) -> str:
    return _evento_xml(_grupo("rGeVeCan", _tag("Id", cdc), _tag("mOtEve", _motivo_evento(motivo))))


def evento_inutilizacion(timbrado: str, establecimiento: str, punto: str,
                         desde: int, hasta: int, tipo_de: str, motivo: str) -> str:
    return _evento_xml(_grupo(
        "rGeVeInu", _tag("dNumTim", f"{int(timbrado):08d}"),
        _tag("dEst", f"{int(establecimiento):03d}"), _tag("dPunExp", f"{int(punto):03d}"),
        _tag("dNumIn", f"{int(desde):07d}"), _tag("dNumFin", f"{int(hasta):07d}"),
        _tag("iTiDE", int(tipo_de)), _tag("mOtEve", _motivo_evento(motivo))))


def firmar_evento(xml: str, cert_pem: str, key_pem: str, key_pass: str | None = None) -> str:
    """Firma <rEve> (mismos algoritmos que el DE); la firma queda dentro de <rGesEve>."""
    from lxml import etree
    from signxml import XMLSigner, methods
    m = re.search(r"<rGesEve>.*</rGesEve>", xml, re.S)
    if m is None or '<rEve Id="' not in m.group(0):
        raise ErrorFE("El XML del evento no tiene <rGesEve><rEve>")
    # rGesEve se firma como documento propio (exc-c14n no depende de los ancestros)
    # y se vuelve a poner dentro de gGroupGesEve tal cual quedó
    ges = etree.fromstring(m.group(0).replace("<rGesEve>", f'<rGesEve xmlns="{SIFEN_NS}">', 1)
                           .encode("utf-8"))
    eve = ges.find(f"{{{SIFEN_NS}}}rEve")
    signer = XMLSigner(method=methods.enveloped, signature_algorithm="rsa-sha256",
                       digest_algorithm="sha256",
                       c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#")
    signer.namespaces = {None: DS_NS}
    firmado = signer.sign(ges, key=key_pem.encode(), cert=cert_pem,
                          passphrase=key_pass.encode() if key_pass else None,
                          reference_uri="#" + eve.get("Id"), id_attribute="Id")
    return xml[:m.start()] + etree.tostring(firmado).decode("utf-8") + xml[m.end():]


# --------------------------------------------------------------- KuDE imprimible
def kude_html(con: sqlite3.Connection, de_id: int) -> str:
    k = kude(con, de_id)
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    qr = qr_data(con, de)
    svg = qr_svg(qr["url"])
    import re
    items = re.findall(
        r"<dDesProSer>(.*?)</dDesProSer>.*?<dCantProSer>(.*?)</dCantProSer>.*?"
        r"<dPUniProSer>(.*?)</dPUniProSer>.*?<dTotBruOpeItem>(.*?)</dTotBruOpeItem>",
        de["xml"], re.S)
    if de["tipo_de"] == "07":
        # la remisión no lleva valores: solo descripción y cantidad
        items = [(d, c, 0, 0) for d, c in re.findall(
            r"<dDesProSer>(.*?)</dDesProSer>.*?<dCantProSer>(.*?)</dCantProSer>", de["xml"], re.S)]
    filas = "".join(
        f"<tr><td>{html.escape(d)}</td><td class='n'>{c}</td>"
        f"<td class='n'>{float(p):,.0f}</td><td class='n'>{float(t):,.0f}</td></tr>"
        for d, c, p, t in items)
    faltan = [t for ok, t in ((qr["csc_configurado"], "cargar el Código de Seguridad del "
                               "Contribuyente (CSC)"),
                              (qr["firmado"], "firmar el documento con el certificado del emisor"))
              if not ok]
    aviso = (f"<p class='warn'>QR provisional: falta {' y '.join(faltan)}.</p>"
             if faltan else "")

    def tot(nombre):
        m = re.search(rf"<{nombre}>([^<]*)</{nombre}>", de["xml"])
        return float(m.group(1)) if m else 0.0
    liquidacion = (
        f"Subtotal exento: {tot('dSubExe'):,.0f} · Gravado 5%: {tot('dSub5'):,.0f} · "
        f"Gravado 10%: {tot('dSub10'):,.0f}<br>Liquidación del IVA: 5% {tot('dIVA5'):,.0f} · "
        f"10% {tot('dIVA10'):,.0f} · <b>Total IVA {tot('dTotIVA'):,.0f}</b>")
    cdc_grupos = " ".join(k["cdc"][i:i + 4] for i in range(0, len(k["cdc"]), 4))
    return f"""<!doctype html><html lang="es"><meta charset="utf-8">
<title>KuDE {k['numero']}</title>
<style>
 body{{font:13px/1.5 system-ui,sans-serif;color:#111;max-width:720px;margin:20px auto;padding:0 16px}}
 h1{{font-size:16px;margin:0}} .box{{border:1px solid #999;border-radius:6px;padding:10px 12px;margin:8px 0}}
 .grid{{display:grid;grid-template-columns:1fr 180px;gap:12px;align-items:start}}
 table{{width:100%;border-collapse:collapse;margin:8px 0}} th,td{{border:1px solid #bbb;padding:5px 7px;text-align:left}}
 td.n,th.n{{text-align:right;font-variant-numeric:tabular-nums}} .muted{{color:#666}}
 .warn{{color:#a00;font-size:12px}} .qr svg{{width:170px;height:170px}}
 @media print{{body{{margin:0}}}}
</style>
<div class="grid">
  <div>
    <h1>KuDE de {k['tipo'][:1].upper() + k['tipo'][1:]}</h1>
    <p class="muted">Representación gráfica del Documento Electrónico</p>
    <div class="box"><b>{k['emisor']['razon_social']}</b><br>RUC {k['emisor']['ruc']}<br>
      Timbrado {k['timbrado']} · {k['numero']}<br>Fecha de emisión: {k['fecha_emision']}</div>
    <div class="box">Receptor: <b>{html.escape(k['receptor']['nombre'] or 'Consumidor final')}</b>
      {(' · RUC ' + k['receptor']['ruc']) if k['receptor']['ruc'] else ''}</div>
  </div>
  <div class="qr">{svg}<div class="muted" style="font-size:11px">Consulta: ekuatia.set.gov.py</div></div>
</div>
<table><thead><tr><th>Descripción</th><th class="n">Cant.</th><th class="n">P. unit.</th><th class="n">Total</th></tr></thead>
<tbody>{filas}</tbody></table>
<div class="box">{liquidacion}</div>
<div class="box"><b>Total del documento: {k['total']:,.0f} Gs</b><br>
  Estado SIFEN: {k['estado']} · Ambiente: {k['ambiente']}</div>
<div class="box" style="font-size:12px;letter-spacing:.5px">CDC: <b>{cdc_grupos}</b><br>
  <span class="muted">Consultá la validez de este documento con el CDC o el QR en ekuatia.set.gov.py.
  El documento legal es el XML aprobado por la SET; este KuDE es su representación gráfica.</span></div>
{aviso}
</html>"""


# --------------------------------------------------------------- consulta
def kude(con: sqlite3.Connection, de_id: int) -> dict:
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    if de is None:
        raise ErrorFE(f"DE {de_id} no existe")
    emisor = emisor_config(con)
    qr = qr_data(con, de)
    return {
        "id": de["id"],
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
        "qr": qr["url"],
        "qr_firmado": qr["firmado"],
        "csc_configurado": qr["csc_configurado"],
        "consulta_publica": f"{QR_BASE}?nVersion=150&Id={de['cdc']}",
    }


def listar(con: sqlite3.Connection, estado: str | None = None) -> list[dict]:
    sql = "SELECT id, tipo_de, establecimiento, punto, numero, cdc, total, estado, fecha_emision FROM documento_electronico"
    params: list = []
    if estado:
        sql += " WHERE estado = ?"
        params.append(estado)
    sql += " ORDER BY id DESC"
    return [dict(r) for r in con.execute(sql, params)]
