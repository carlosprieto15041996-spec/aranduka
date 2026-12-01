"""Comprobantes electrónicos SIFEN **recibidos** (compras) y eventos del receptor.

Guía técnica SIFEN del estudio (dic. 2026), secciones 3.2 y 4:

- Lectura directa del XML: del archivo que manda el proveedor se sacan
  `<DE Id>` (CDC de 44 dígitos), `<gEmis>`, `<gTimb>`, `<dFeEmiDE>`, los ítems y
  `<gTotSub>`, se valida el CDC (módulo 11) y que el receptor sea la empresa, y
  se arma el borrador de la compra (el mismo que devuelve la lectura por foto).
  El XML se guarda como adjunto: el documento legal es el XML aprobado, no el
  KuDE, y hay que conservarlo 5 años (Ley 125/91 art. 164).
- Un mismo CDC no se puede cargar dos veces (duplicaría la compra en el
  registro RG 90/2021): lo controla `facturas.registrar(cdc=…)`.
- Eventos del receptor: conformidad y disconformidad (hasta 45 días corridos
  desde la recepción) y desconocimiento (operación que nunca existió).

El XML de los eventos sigue el esquema siRecepEvento v150; antes de usarlo en
producción conviene probarlo en el ambiente de test de la SET.
"""
from __future__ import annotations

import sqlite3
from datetime import date

from . import facturacion_electronica as fe
from .db import auditar

NS = "{http://ekuatia.set.gov.py/sifen/xsd}"
PLAZO_EVENTO_RECEPTOR_DIAS = 45
EVENTOS_RECEPTOR = ("CONFORMIDAD", "DISCONFORMIDAD", "DESCONOCIMIENTO")


class ErrorSifenRecibido(Exception):
    pass


# ------------------------------------------------------------------ lectura del XML
def _parser():
    from lxml import etree
    # el archivo viene de afuera: sin DTD, sin entidades externas ni red
    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False,
                           huge_tree=False, remove_comments=True)


def _t(nodo, ruta: str) -> str | None:
    """Texto del primer descendiente que coincide (ruta con '/' sin espacio de nombres)."""
    if nodo is None:
        return None
    x = nodo.find(".//" + "/".join(NS + p for p in ruta.split("/")))
    if x is None:  # XML sin espacio de nombres (algunos sistemas lo omiten)
        x = nodo.find(".//" + ruta)
    return (x.text or "").strip() if x is not None and x.text is not None else None


def _n(valor) -> float:
    try:
        return float(valor) if valor not in (None, "") else 0.0
    except ValueError:
        return 0.0


def leer_xml(datos: bytes) -> dict:
    """Datos de un DTE a partir de su XML (rDE). Lanza ErrorSifenRecibido si no es
    un documento SIFEN válido."""
    from lxml import etree
    if len(datos) > 5 * 1024 * 1024:
        raise ErrorSifenRecibido("El archivo XML es demasiado grande")
    try:
        raiz = etree.fromstring(datos, _parser())
    except etree.XMLSyntaxError as e:
        raise ErrorSifenRecibido(f"El archivo no es un XML válido: {e}") from e
    de = raiz.find(f".//{NS}DE")
    if de is None:
        de = raiz.find(".//DE")
    if de is None:
        raise ErrorSifenRecibido("El XML no tiene el nodo <DE> de un documento SIFEN")
    cdc = "".join(ch for ch in (de.get("Id") or "") if ch.isdigit())
    if not fe.validar_cdc(cdc):
        raise ErrorSifenRecibido("El CDC del documento no es válido (44 dígitos y su dígito "
                                 "verificador módulo 11)")
    tipo_de = (_t(de, "gTimb/iTiDE") or cdc[:2]).zfill(2)
    est, punto, num = _t(de, "gTimb/dEst"), _t(de, "gTimb/dPunExp"), _t(de, "gTimb/dNumDoc")
    ruc_em, dv_em = _t(de, "gEmis/dRucEm"), _t(de, "gEmis/dDVEmi")
    items = []
    for it in de.iter(f"{NS}gCamItem", "gCamItem"):
        tasa = _n(_t(it, "gCamIVA/dTasaIVA"))
        afec = _t(it, "gCamIVA/iAfecIVA") or "1"
        items.append({
            "descripcion": (_t(it, "dDesProSer") or "Ítem")[:120],
            "cantidad": _n(_t(it, "dCantProSer")) or 1,
            "precio_unitario": _n(_t(it, "gValorItem/dPUniProSer")),
            "iva_tasa": 0.0 if afec in ("2", "3") else (0.05 if tasa == 5 else (0.10 if tasa == 10 else 0.0)),
        })
    sub_exe = _n(_t(de, "gTotSub/dSubExe")) + _n(_t(de, "gTotSub/dSubExo"))
    iva5, iva10 = _n(_t(de, "gTotSub/dIVA5")), _n(_t(de, "gTotSub/dIVA10"))
    sub5, sub10 = _n(_t(de, "gTotSub/dSub5")), _n(_t(de, "gTotSub/dSub10"))
    fecha = (_t(de, "gDatGralOpe/dFeEmiDE") or "")[:10]
    cond = _t(de, "gCamCond/iCondOpe")
    return {
        "cdc": cdc, "tipo_de": tipo_de,
        "tipo_de_desc": fe.TIPOS_DE.get(tipo_de, tipo_de),
        "timbrado": _t(de, "gTimb/dNumTim"),
        "numero": f"{est}-{punto}-{num}" if est and punto and num else None,
        "fecha": fecha or None,
        "ruc_emisor": f"{ruc_em}-{dv_em}" if ruc_em else None,
        "nombre_emisor": _t(de, "gEmis/dNomEmi"),
        "ruc_receptor": (f"{_t(de, 'gDatRec/dRucRec')}-{_t(de, 'gDatRec/dDVRec')}"
                         if _t(de, "gDatRec/dRucRec") else None),
        "nombre_receptor": _t(de, "gDatRec/dNomRec"),
        "condicion": "CREDITO" if cond == "2" else "CONTADO",
        "items": items,
        "gravado_10": round(sub10 - iva10, 2), "iva_10": iva10,
        "gravado_5": round(sub5 - iva5, 2), "iva_5": iva5,
        "exento": sub_exe,
        "total": _n(_t(de, "gTotSub/dTotGralOpe")) or round(sub_exe + sub5 + sub10, 2),
        "firmado": raiz.find(".//{http://www.w3.org/2000/09/xmldsig#}Signature") is not None,
        "qr": _t(raiz, "gCamFuFD/dCarQR"),
    }


def borrador_compra(con: sqlite3.Connection, datos: bytes, ruc_propio: str | None) -> dict:
    """Lee el XML recibido y devuelve los `campos` de la compra (mismo formato que la
    lectura por foto) con los controles de la guía: receptor = la empresa, CDC no
    cargado antes, documento firmado."""
    d = leer_xml(datos)
    revisar = []
    propio = (ruc_propio or "").split("-")[0].lstrip("0")
    rec = (d["ruc_receptor"] or "").split("-")[0].lstrip("0")
    emi = (d["ruc_emisor"] or "").split("-")[0].lstrip("0")
    if propio and emi == propio:
        raise ErrorSifenRecibido("Ese comprobante lo emitió esta misma empresa: las ventas "
                                 "electrónicas se registran al emitirlas, no importando su XML")
    if propio and rec and rec != propio:
        raise ErrorSifenRecibido(
            f"El comprobante está emitido a otro RUC ({d['ruc_receptor']}), no a esta empresa")
    dup = con.execute("SELECT numero FROM factura WHERE cdc = ? AND estado != 'ANULADA'",
                      (d["cdc"],)).fetchone()
    if dup:
        raise ErrorSifenRecibido(f"Ese comprobante ya está cargado (factura {dup['numero']}, "
                                 f"CDC {d['cdc']})")
    if not d["firmado"]:
        revisar.append("El XML no trae la firma digital: verificá el CDC en e-Kuatia antes de "
                       "tomar el crédito fiscal.")
    revisar.append("Verificá que el CDC figure como «Aprobado» en e-Kuatia (QR del KuDE) antes "
                   "de deducir el IVA y el gasto.")
    return {**d, "confianza": 1.0, "monto_dudoso": False, "revisar": revisar,
            "ruc": d["ruc_emisor"]}


# ------------------------------------------------------------------ eventos del receptor
def evento_xml(tipo: str, d: dict, motivo: str | None = None, hoy: date | None = None) -> str:
    """XML del evento del receptor (gGroupTiEvt del esquema siRecepEvento v150)."""
    hoy = hoy or date.today()
    _tag, _grupo = fe._tag, fe._grupo
    if tipo == "CONFORMIDAD":
        g = _grupo("rGeVeConf", _tag("Id", d["cdc"]), _tag("iTipConf", 1),
                   _tag("dFecRecep", f"{hoy.isoformat()}T00:00:00"))
    elif tipo == "DISCONFORMIDAD":
        g = _grupo("rGeVeDisconf", _tag("Id", d["cdc"]), _tag("mOtEve", fe._motivo_evento(motivo)))
    elif tipo == "DESCONOCIMIENTO":
        ruc, _, dv = (d.get("ruc_propio") or "").partition("-")
        g = _grupo("rGeVeDescon", _tag("Id", d["cdc"]),
                   _tag("dFecEmi", f"{d['fecha']}T00:00:00"),
                   _tag("dFecRecep", f"{hoy.isoformat()}T00:00:00"),
                   _tag("iTipRec", 1), _tag("dNomRec", d.get("nombre_propio") or ""),
                   _tag("dRucRec", ruc), _tag("dDVRec", dv),
                   _tag("mOtEve", fe._motivo_evento(motivo)))
    else:
        raise ErrorSifenRecibido(f"Evento desconocido: {tipo}")
    return fe._evento_xml(g)


def evento_receptor(con: sqlite3.Connection, factura_id: int, tipo: str,
                    motivo: str | None = None, transmisor=None, hoy: date | None = None,
                    usuario: str = "sistema") -> dict:
    """Conformidad / disconformidad / desconocimiento de una compra con CDC."""
    tipo = (tipo or "").upper()
    if tipo not in EVENTOS_RECEPTOR:
        raise ErrorSifenRecibido(f"Evento inválido. Opciones: {', '.join(EVENTOS_RECEPTOR)}")
    f = con.execute("SELECT * FROM factura WHERE id = ?", (factura_id,)).fetchone()
    if f is None:
        raise ErrorSifenRecibido("La factura no existe")
    if f["tipo"] != "COMPRA" or not f["cdc"]:
        raise ErrorSifenRecibido("Los eventos del receptor son para compras con comprobante "
                                 "electrónico (CDC)")
    hoy = hoy or date.today()
    dias = (hoy - date.fromisoformat(f["fecha"])).days
    if tipo != "DESCONOCIMIENTO" and dias > PLAZO_EVENTO_RECEPTOR_DIAS:
        raise ErrorSifenRecibido(
            f"Pasaron {dias} días desde el comprobante: la {tipo.lower()} se informa dentro de "
            f"los {PLAZO_EVENTO_RECEPTOR_DIAS} días corridos")
    if tipo != "CONFORMIDAD" and not (motivo and motivo.strip()):
        raise ErrorSifenRecibido("Indicá el motivo")
    from . import config
    d = {"cdc": f["cdc"], "fecha": f["fecha"],
         "ruc_propio": f"{config.get(con, 'fe_ruc', '')}-{config.get(con, 'fe_dv', '')}",
         "nombre_propio": config.get(con, "fe_razon_social", "")}
    xml = evento_xml(tipo, d, motivo, hoy)
    resp = (transmisor or fe.transmisor_por_defecto(con)).enviar_evento(xml)
    ok = resp.get("estado") == "APROBADO"
    con.execute("UPDATE factura SET evento_sifen = ? WHERE id = ?",
                (f"{tipo}{'' if ok else ' (rechazado)'} {hoy.isoformat()}", factura_id))
    auditar(con, f"evento_{tipo.lower()}", "factura", factura_id,
            f"{f['cdc']} · {motivo or ''} · {resp}", usuario)
    con.commit()
    if not ok:
        raise ErrorSifenRecibido(f"La SET rechazó el evento: {resp.get('mensaje') or resp}")
    return {"factura_id": factura_id, "evento": tipo, "respuesta": resp}
