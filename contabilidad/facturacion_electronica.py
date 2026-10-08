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
    total_general = 0.0
    total_iva = 0.0
    filas_items = []
    for it in items:
        bruto = round(it["cantidad"] * it["precio_unitario"], 2)
        tasa = it["iva"]
        # IVA incluido en el precio (criterio habitual en PY)
        iva_monto = round(bruto - bruto / (1 + tasa), 2) if tasa else 0.0
        total_general += bruto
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
          codigo_seguridad: str | None = None, usuario: str = "sistema",
          commit: bool = True) -> int:
    if tipo_de not in TIPOS_DE:
        raise ErrorFE(f"Tipo de documento electrónico inválido: {tipo_de}")
    if not items:
        raise ErrorFE("El documento electrónico necesita al menos un ítem")
    emisor = emisor_config(con)
    est, punto = emisor["fe_establecimiento"], emisor["fe_punto"]
    fecha_emision = fecha_emision or date.today().isoformat()
    codigo_seguridad = codigo_seguridad or f"{secrets.randbelow(10**9):09d}"

    for it in items:
        it.setdefault("iva", config.get_float(con, "py_iva_general", 0.10))
        it.setdefault("cantidad", 1)
        it["cantidad"] = float(it["cantidad"])
        it["precio_unitario"] = float(it["precio_unitario"])

    total = round(sum(round(it["cantidad"] * it["precio_unitario"], 2) for it in items), 2)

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
            break
        except sqlite3.IntegrityError as ex:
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


# WSDL de los web services de SIFEN (síncronos).
SIFEN_WS = {
    "test": "https://sifen-test.set.gov.py/de/ws/sync/recibe.wsdl",
    "produccion": "https://sifen.set.gov.py/de/ws/sync/recibe.wsdl",
}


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
        fuente = os.environ.get("ARANDUKA_FE_CERT_P12", "").strip()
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
        clave = os.environ.get("ARANDUKA_FE_CERT_PASS")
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

    def _post(self, sobre: str) -> str:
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
                self.wsdl, data=sobre.encode("utf-8"), method="POST",
                headers={"Content-Type": "application/soap+xml; charset=utf-8"})
            with urllib.request.urlopen(req, context=ctx, timeout=self.timeout) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as ex:
            cuerpo = ex.read().decode("utf-8", "replace")
            if "dEstRes" in cuerpo:   # SIFEN a veces responde el rechazo con HTTP 400/500
                return cuerpo
            raise ErrorFE(f"SIFEN respondió HTTP {ex.code}: {cuerpo[:300]}") from ex
        except (urllib.error.URLError, OSError) as ex:
            raise ErrorFE(f"No se pudo conectar con SIFEN ({self.wsdl}): {ex}") from ex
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


def transmisor_por_defecto(con: sqlite3.Connection) -> Transmisor:
    """SIFEN real si hay certificado cargado; si no, el simulado de siempre."""
    certificado = cargar_certificado()
    if certificado is None:
        return TransmisorSimulado()
    return TransmisorSIFEN(config.get(con, "fe_ambiente", "test") or "test",
                           certificado=certificado)


def transmitir(con: sqlite3.Connection, de_id: int, transmisor: Transmisor | None = None,
               usuario: str = "sistema", commit: bool = True) -> dict:
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    if de is None:
        raise ErrorFE(f"DE {de_id} no existe")
    if de["estado"] not in ("GENERADO", "FIRMADO", "RECHAZADO"):
        raise ErrorFE(f"El DE está en estado {de['estado']}, no se puede transmitir")
    transmisor = transmisor or transmisor_por_defecto(con)
    try:
        if isinstance(transmisor, TransmisorSIFEN) and transmisor.certificado \
                and not digest_de(de["xml"]):
            firmar(con, de_id, transmisor.certificado, usuario=usuario, commit=False)
            de = con.execute("SELECT * FROM documento_electronico WHERE id = ?",
                             (de_id,)).fetchone()
        resp = transmisor.enviar(de)
    except Exception:
        if commit:
            con.rollback()
        raise
    estado = "APROBADO" if resp.get("estado") == "APROBADO" else "RECHAZADO"
    import json
    con.execute("UPDATE documento_electronico SET estado = ?, respuesta = ? WHERE id = ?",
                (estado, json.dumps(resp, ensure_ascii=False), de_id))
    auditar(con, "transmitir", "documento_electronico", de_id, estado, usuario)
    if commit:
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
    id_csc = config.get(con, "fe_id_csc", "0001") or "0001"
    csc = config.get(con, "fe_csc", "") or ""
    total = f"{de['total']:.2f}"
    # dTotIVA: IVA total del documento
    iva = con.execute(
        "SELECT xml FROM documento_electronico WHERE id = ?", (de["id"],)).fetchone()
    tot_iva = "0"
    try:
        import re
        m = re.search(r"<dTotIVA>([\d.]+)</dTotIVA>", iva["xml"]) if iva else None
        tot_iva = m.group(1) if m else "0"
    except Exception:
        pass
    n_items = de["xml"].count("<gCamItem>") if "xml" in de.keys() else 1

    pares = [
        ("nVersion", "150"),
        ("Id", de["cdc"]),
        ("dFeEmiDE", _hex(de["fecha_emision"])),
    ]
    if de["ruc_receptor"]:
        pares.append(("dRucRec", str(de["ruc_receptor"]).split("-")[0]))
    else:
        pares.append(("dNumIDRec", "0"))
    pares += [
        ("dTotGralOpe", _hex(total)),
        ("dTotIVA", _hex(tot_iva)),
        ("cItems", str(n_items or 1)),
        ("DigestValue", _hex(digest_value) if digest_value else ""),
        ("IdCSC", id_csc),
    ]
    query = "&".join(f"{k}={v}" for k, v in pares)
    hash_qr = hashlib.sha256((query + csc).encode("utf-8")).hexdigest()
    url = f"{QR_BASE}?{query}&cHashQR={hash_qr}"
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
def _evento_xml(cuerpo: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rGesEve xmlns="http://ekuatia.set.gov.py/sifen/xsd">\n'
        f'  <rEve><dFecFirma>{datetime.now().isoformat(timespec="seconds")}</dFecFirma>\n'
        f'{cuerpo}\n  </rEve>\n</rGesEve>\n'
    )


def evento_cancelacion(cdc: str, motivo: str) -> str:
    m = html.escape(motivo, quote=True)[:500]
    return _evento_xml(
        f'    <gGroupTiEvt><rGeVeCan><Id>{cdc}</Id><mOtEve>{m}</mOtEve></rGeVeCan></gGroupTiEvt>')


def evento_inutilizacion(timbrado: str, establecimiento: str, punto: str,
                         desde: int, hasta: int, tipo_de: str, motivo: str) -> str:
    m = html.escape(motivo, quote=True)[:500]
    return _evento_xml(
        '    <gGroupTiEvt><rGeVeInu>'
        f'<dNumTim>{timbrado}</dNumTim><dEst>{int(establecimiento):03d}</dEst>'
        f'<dPunExp>{int(punto):03d}</dPunExp>'
        f'<dNumIn>{int(desde):07d}</dNumIn><dNumFin>{int(hasta):07d}</dNumFin>'
        f'<iTiDE>{tipo_de}</iTiDE><mOtEve>{m}</mOtEve></rGeVeInu></gGroupTiEvt>')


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
    <h1>KuDE — {k['tipo']}</h1>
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
<div class="box"><b>Total del documento: {k['total']:,.0f} Gs</b><br>
  Estado SIFEN: {k['estado']} · Ambiente: {k['ambiente']}</div>
<div class="box muted" style="font-size:11px;word-break:break-all">CDC: {k['cdc']}</div>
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
