"""Documentos electrónicos (DTE) RECIBIDOS de proveedores.

El XML firmado y aprobado por SIFEN es el único comprobante legal; el KuDE (PDF)
es solo su representación gráfica. Este módulo:

- lee el XML que manda el proveedor (CDC, emisor, receptor, timbrado, ítems y
  totales), controla que el CDC sea válido y que el receptor sea esta empresa;
- lo guarda tal cual (se conserva con la base y sus copias, como pide la
  prescripción de 5 años) y no deja cargar dos veces el mismo CDC;
- registra la compra a partir del XML, sin tipeo;
- consulta a la SET si el CDC existe (antes de usar el crédito fiscal);
- arma y envía los eventos del receptor: conformidad, disconformidad y
  desconocimiento (Manual Técnico SIFEN v150, esquema siRecepEvento).

Los eventos y la consulta usan el certificado digital de la empresa; sin él, el
transmisor es el simulado (no sale nada hacia la SET). Nunca se probó contra la
SET real.
"""
from __future__ import annotations

import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import date

from . import config
from .db import auditar
from .facturacion_electronica import (ErrorFE, TIPOS_DE, Transmisor, _evento_xml, _grupo,
                                      _motivo_evento, _tag, transmisor_por_defecto, validar_cdc)

EVENTOS_RECEPTOR = {
    "CONFORMIDAD": "Conformidad",
    "DISCONFORMIDAD": "Disconformidad",
    "DESCONOCIMIENTO": "Desconocimiento",
}


def _sin_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _texto(raiz, nombre: str) -> str | None:
    for el in raiz.iter():
        if _sin_ns(el.tag) == nombre:
            return (el.text or "").strip()
    return None


def _num(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def leer_xml(xml: str) -> dict:
    """Extrae del XML SIFEN lo que hace falta para registrar la compra."""
    if not xml or "<" not in xml:
        raise ErrorFE("El archivo no es un XML")
    # un XML de SIFEN no trae DTD: rechazarla evita entidades externas o expansivas
    if re.search(r"<!(DOCTYPE|ENTITY)", xml, re.I):
        raise ErrorFE("XML no válido: trae una declaración DOCTYPE/ENTITY")
    try:
        raiz = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except ET.ParseError as e:
        raise ErrorFE(f"XML mal formado: {e}") from e
    de = next((el for el in raiz.iter() if _sin_ns(el.tag) == "DE"), None)
    if de is None:
        raise ErrorFE("No es un documento electrónico de SIFEN (falta el nodo <DE>)")
    cdc = (de.get("Id") or "").strip()
    if not validar_cdc(cdc):
        raise ErrorFE(f"El CDC del documento no es válido: {cdc or '(vacío)'}")
    tipo = f"{int(_texto(de, 'iTiDE') or 0):02d}"
    items = []
    for it in (el for el in de.iter() if _sin_ns(el.tag) == "gCamItem"):
        afec = _texto(it, "iAfecIVA") or "1"
        tasa = _num(_texto(it, "dTasaIVA"))
        if afec == "4":
            raise ErrorFE("El documento tiene ítems gravados parcialmente: cargalo a mano")
        items.append({
            "descripcion": _texto(it, "dDesProSer") or "Ítem",
            "cantidad": _num(_texto(it, "dCantProSer")) or 1,
            "precio_unitario": _num(_texto(it, "dPUniProSer")),
            "iva_tasa": (tasa / 100) if afec == "1" and tasa in (5, 10) else 0.0,
        })
    fecha = (_texto(de, "dFeEmiDE") or "")[:10]
    return {
        "cdc": cdc,
        "tipo_de": tipo,
        "timbrado": _texto(de, "dNumTim") or "",
        "numero": "-".join(x for x in (_texto(de, "dEst"), _texto(de, "dPunExp"),
                                        _texto(de, "dNumDoc")) if x),
        "fecha_emision": fecha,
        "ruc_emisor": _texto(de, "dRucEm") or "",
        "dv_emisor": _texto(de, "dDVEmi") or "",
        "nombre_emisor": _texto(de, "dNomEmi") or "",
        "ruc_receptor": _texto(de, "dRucRec") or "",
        "nombre_receptor": _texto(de, "dNomRec") or "",
        "condicion": "CREDITO" if (_texto(de, "iCondOpe") or "1") == "2" else "CONTADO",
        "total": _num(_texto(de, "dTotGralOpe")),
        "iva5": _num(_texto(de, "dIVA5")),
        "iva10": _num(_texto(de, "dIVA10")),
        "items": items,
        "firmado": any(_sin_ns(el.tag) == "Signature" for el in raiz.iter()),
    }


def borrador_compra(con: sqlite3.Connection, xml: str, usuario: str = "sistema") -> dict:
    """Para "Cargar por foto" con un .xml: lee el DE del proveedor, lo guarda en
    recibidas (el documento legal es el XML) y devuelve los `campos` del borrador
    de compra, con el mismo formato que la lectura por foto. Al registrar la
    factura con ese CDC queda vinculada (ver facturas.registrar)."""
    d = leer_xml(xml)
    propio = re.sub(r"\D", "", config.get(con, "fe_ruc", "") or "").lstrip("0")
    if propio and d["ruc_emisor"].lstrip("0") == propio:
        raise ErrorFE("Ese comprobante lo emitió esta misma empresa: las ventas electrónicas "
                      "se registran al emitirlas, no importando su XML")
    if d["tipo_de"] != "01":
        raise ErrorFE(f"Por acá se carga una factura electrónica; esto es "
                      f"{TIPOS_DE.get(d['tipo_de'], d['tipo_de'])}: importalo en Facturas "
                      "electrónicas recibidas")
    dup = con.execute("SELECT numero FROM factura WHERE cdc = ? AND estado != 'ANULADA'",
                      (d["cdc"],)).fetchone()
    if dup:
        raise ErrorFE(f"Ese comprobante ya está cargado (factura {dup['numero']}, CDC {d['cdc']})")
    previo = con.execute("SELECT evento FROM de_recibido WHERE cdc = ?", (d["cdc"],)).fetchone()
    if previo is None:
        importar_xml(con, xml, usuario)            # controla el RUC del receptor
    elif previo["evento"] in ("DISCONFORMIDAD", "DESCONOCIMIENTO"):
        raise ErrorFE(f"Marcaste {previo['evento'].lower()} sobre este documento: no se registra")
    revisar = []
    if not d["firmado"]:
        revisar.append("El XML no trae la firma digital: verificá el CDC en e-Kuatia antes de "
                       "tomar el crédito fiscal.")
    revisar.append("Verificá que el CDC figure como «Aprobado» en e-Kuatia (QR del KuDE) antes "
                   "de deducir el IVA y el gasto.")
    ruc = f"{d['ruc_emisor']}-{d['dv_emisor']}" if d["dv_emisor"] else d["ruc_emisor"]
    return {"cdc": d["cdc"], "tipo_de": d["tipo_de"], "timbrado": d["timbrado"],
            "numero": d["numero"], "fecha": d["fecha_emision"], "ruc_emisor": ruc,
            "nombre_emisor": d["nombre_emisor"], "ruc_receptor": d["ruc_receptor"],
            "nombre_receptor": d["nombre_receptor"], "condicion": d["condicion"],
            "items": d["items"], "total": d["total"], "iva_10": d["iva10"], "iva_5": d["iva5"],
            "confianza": 1.0, "monto_dudoso": False, "revisar": revisar, "ruc": ruc}


def importar_xml(con: sqlite3.Connection, xml: str, usuario: str = "sistema") -> dict:
    d = leer_xml(xml)
    mi_ruc = re.sub(r"\D", "", config.get(con, "fe_ruc", "") or "")
    if d["ruc_receptor"] and mi_ruc and re.sub(r"\D", "", d["ruc_receptor"]) != mi_ruc:
        raise ErrorFE(f"El documento está hecho a otro RUC ({d['ruc_receptor']}), "
                      f"no a esta empresa ({mi_ruc})")
    if not d["ruc_receptor"]:
        raise ErrorFE("El documento no identifica al receptor con RUC: no sirve para "
                      "el crédito fiscal ni como gasto de la empresa")
    if con.execute("SELECT 1 FROM de_recibido WHERE cdc = ?", (d["cdc"],)).fetchone():
        raise ErrorFE(f"Ese documento ya se importó (CDC {d['cdc']})")
    cur = con.execute(
        "INSERT INTO de_recibido (cdc, tipo_de, timbrado, numero, fecha_emision, ruc_emisor, "
        "dv_emisor, nombre_emisor, ruc_receptor, total, iva5, iva10, xml) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (d["cdc"], d["tipo_de"], d["timbrado"], d["numero"], d["fecha_emision"],
         d["ruc_emisor"], d["dv_emisor"], d["nombre_emisor"], d["ruc_receptor"],
         d["total"], d["iva5"], d["iva10"], xml))
    auditar(con, "importar", "de_recibido", cur.lastrowid, d["cdc"], usuario)
    con.commit()
    return {"id": cur.lastrowid, **{k: v for k, v in d.items() if k != "items"},
            "items": len(d["items"])}


def _obtener(con, recibido_id: int) -> sqlite3.Row:
    r = con.execute("SELECT * FROM de_recibido WHERE id = ?", (recibido_id,)).fetchone()
    if r is None:
        raise ErrorFE(f"Documento recibido {recibido_id} no existe")
    return r


def listar(con: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT id, cdc, tipo_de, timbrado, numero, fecha_emision, ruc_emisor, dv_emisor, "
        "nombre_emisor, total, iva5, iva10, estado_sifen, evento, factura_id, creado_en "
        "FROM de_recibido ORDER BY fecha_emision DESC, id DESC")]


def registrar_compra(con: sqlite3.Connection, recibido_id: int, *, cuenta: str | None = None,
                     usuario: str = "sistema") -> dict:
    """Carga la factura de compra con los datos del XML (proveedor por RUC; si no
    existe, se crea)."""
    from . import facturas, terceros
    r = _obtener(con, recibido_id)
    if r["factura_id"]:
        raise ErrorFE("Ese documento ya está registrado como compra")
    if r["tipo_de"] != "01":
        raise ErrorFE(f"Solo se registra como compra una factura electrónica; esto es "
                      f"{TIPOS_DE.get(r['tipo_de'], r['tipo_de'])}")
    if r["evento"] in ("DISCONFORMIDAD", "DESCONOCIMIENTO"):
        raise ErrorFE(f"Marcaste {r['evento'].lower()} sobre este documento: no se registra")
    d = leer_xml(r["xml"])
    nif = f"{r['ruc_emisor']}-{r['dv_emisor']}" if r["dv_emisor"] else r["ruc_emisor"]
    t = con.execute("SELECT id FROM tercero WHERE tipo = 'PROVEEDOR' AND (nif = ? OR nif = ?)",
                    (nif, r["ruc_emisor"])).fetchone()
    try:
        tercero_id = t["id"] if t else terceros.crear(
            con, "PROVEEDOR", r["nombre_emisor"] or nif, nif, usuario=usuario, commit=False)
        fid = facturas.registrar(
            con, "COMPRA", tercero_id, r["numero"], r["fecha_emision"],
            [facturas.Item(i["descripcion"], i["precio_unitario"], i["cantidad"], i["iva_tasa"])
             for i in d["items"]],
            timbrado=r["timbrado"], condicion=d["condicion"], cuenta=cuenta,
            origen="INTEGRACION", cdc=r["cdc"], usuario=usuario, commit=False)
        con.execute("UPDATE de_recibido SET factura_id = ? WHERE id = ?", (fid, recibido_id))
        auditar(con, "registrar_compra", "de_recibido", recibido_id, f"factura {fid}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    total = con.execute("SELECT total FROM factura WHERE id = ?", (fid,)).fetchone()["total"]
    aviso = (None if abs(total - r["total"]) < 1 else
             f"El total registrado ({total:,.0f}) no coincide con el del XML ({r['total']:,.0f}): revisalo")
    return {"factura_id": fid, "aviso": aviso}


def verificar(con: sqlite3.Connection, recibido_id: int, transmisor: Transmisor | None = None,
              usuario: str = "sistema") -> dict:
    """Pregunta a la SET si el CDC existe (aprobado). Sin certificado no hay consulta."""
    r = _obtener(con, recibido_id)
    cons = (transmisor or transmisor_por_defecto(con)).consultar(r["cdc"])
    if cons.get("codigo") is None and not cons.get("encontrado"):
        return {"estado_sifen": r["estado_sifen"], "mensaje": cons.get("mensaje"),
                "consulta_publica": consulta_publica(r["cdc"])}
    estado = "APROBADO" if cons.get("encontrado") else "NO_ENCONTRADO"
    con.execute("UPDATE de_recibido SET estado_sifen = ? WHERE id = ?", (estado, recibido_id))
    auditar(con, "verificar", "de_recibido", recibido_id, estado, usuario)
    con.commit()
    return {"estado_sifen": estado, "mensaje": cons.get("mensaje"),
            "consulta_publica": consulta_publica(r["cdc"])}


def consulta_publica(cdc: str) -> str:
    return f"https://ekuatia.set.gov.py/consultas/qr?nVersion=150&Id={cdc}"


# ------------------------------------------------------------- eventos del receptor
def evento_conformidad(cdc: str, fecha_recepcion: str, total: bool = True) -> str:
    return _evento_xml(_grupo("rGeVeConf", _tag("Id", cdc), _tag("iTipConf", 1 if total else 2),
                              _tag("dFecRecep", f"{fecha_recepcion}T00:00:00")))


def evento_disconformidad(cdc: str, motivo: str) -> str:
    return _evento_xml(_grupo("rGeVeDisconf", _tag("Id", cdc), _tag("mOtEve", _motivo_evento(motivo))))


def evento_desconocimiento(cdc: str, fecha_emision: str, fecha_recepcion: str, ruc: str,
                           dv: str, nombre: str, motivo: str) -> str:
    return _evento_xml(_grupo(
        "rGeVeDescon", _tag("Id", cdc), _tag("dFecEmi", f"{fecha_emision}T00:00:00"),
        _tag("dFecRecep", f"{fecha_recepcion}T00:00:00"), _tag("iTipRec", 1),
        _tag("dNomRec", nombre), _tag("dRucRec", ruc), _tag("dDVRec", dv),
        _tag("mOtEve", _motivo_evento(motivo))))


def enviar_evento(con: sqlite3.Connection, recibido_id: int, tipo: str, *,
                  motivo: str = "", fecha_recepcion: str | None = None, total: bool = True,
                  transmisor: Transmisor | None = None, usuario: str = "sistema") -> dict:
    tipo = (tipo or "").upper()
    if tipo not in EVENTOS_RECEPTOR:
        raise ErrorFE(f"Evento desconocido: {tipo}. Opciones: {', '.join(EVENTOS_RECEPTOR)}")
    r = _obtener(con, recibido_id)
    if r["evento"]:
        raise ErrorFE(f"Ya se envió {r['evento'].lower()} sobre este documento")
    if tipo == "DESCONOCIMIENTO" and r["factura_id"]:
        raise ErrorFE("Está registrado como compra: anulá esa factura antes de desconocerlo")
    recep = fecha_recepcion or (r["creado_en"] or date.today().isoformat())[:10]
    if tipo == "CONFORMIDAD":
        xml = evento_conformidad(r["cdc"], recep, total)
    elif tipo == "DISCONFORMIDAD":
        xml = evento_disconformidad(r["cdc"], motivo)
    else:
        xml = evento_desconocimiento(
            r["cdc"], r["fecha_emision"], recep, config.get(con, "fe_ruc", "") or "",
            config.get(con, "fe_dv", "") or "", config.get(con, "fe_razon_social", "") or "",
            motivo)
    from .facturacion_electronica import enviar_evento_registrado
    resp = enviar_evento_registrado(con, transmisor, tipo, r["cdc"], xml)
    if resp.get("estado") != "APROBADO":
        auditar(con, "evento_rechazado", "de_recibido", recibido_id, f"{tipo}: {resp}", usuario)
        con.commit()
        raise ErrorFE(f"La SET rechazó el evento: {resp.get('mensaje') or resp}")
    con.execute("UPDATE de_recibido SET evento = ?, evento_motivo = ? WHERE id = ?",
                (tipo, motivo or None, recibido_id))
    auditar(con, "evento", "de_recibido", recibido_id, f"{tipo}: {resp.get('mensaje')}", usuario)
    con.commit()
    return {"evento": tipo, "respuesta": resp}
