"""Firma del documento electrónico y transmisión a SIFEN (con certificado de prueba)."""
import base64
import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import facturacion_electronica as fe

pytest.importorskip("signxml")


def _p12(clave: str = "secreto") -> bytes:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nombre = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "EMISOR DE PRUEBA")])
    ahora = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(ahora - dt.timedelta(days=1))
            .not_valid_after(ahora + dt.timedelta(days=30))
            .sign(key, hashes.SHA256()))
    return pkcs12.serialize_key_and_certificates(
        b"emisor", key, cert, None,
        serialization.BestAvailableEncryption(clave.encode()))


@pytest.fixture(scope="module")
def certificado():
    return fe.cargar_certificado(_p12(), "secreto")


@pytest.fixture(autouse=True)
def _sin_cert_en_entorno(monkeypatch):
    monkeypatch.delenv("ARANDUKA_FE_CERT_P12", raising=False)
    monkeypatch.delenv("ARANDUKA_FE_CERT_PASS", raising=False)


def _emitir(con):
    return fe.emitir(con, items=[{"descripcion": "Servicio", "cantidad": 2,
                                  "precio_unitario": 550_000, "iva": 0.10}],
                     ruc_receptor="80012345-6", nombre_receptor="Cliente SA")


def _xml(con, de_id):
    return con.execute("SELECT xml FROM documento_electronico WHERE id = ?",
                       (de_id,)).fetchone()["xml"]


def test_firmar_xmldsig_verificable(con, certificado):
    from signxml import XMLVerifier
    de_id = _emitir(con)
    r = fe.firmar(con, de_id, certificado)
    assert r["estado"] == "FIRMADO" and r["digest"]
    xml = _xml(con, de_id)
    cdc = con.execute("SELECT cdc FROM documento_electronico WHERE id = ?",
                      (de_id,)).fetchone()["cdc"]
    # firma sin prefijo, hermana de <DE>, referencia al CDC, QR después de la firma
    assert '<Signature xmlns="http://www.w3.org/2000/09/xmldsig#">' in xml
    assert f'URI="#{cdc}"' in xml
    assert xml.index("</DE>") < xml.index("<Signature") < xml.index("<gCamFuFD>")
    assert "rsa-sha256" in xml and "xml-exc-c14n" in xml
    XMLVerifier().verify(xml.encode(), x509_cert=certificado[0])
    k = fe.kude(con, de_id)
    assert k["qr_firmado"] is True
    assert f"DigestValue={r['digest'].encode().hex()}" in k["qr"]


def test_refirmar_no_duplica(con, certificado):
    de_id = _emitir(con)
    fe.firmar(con, de_id, certificado)
    fe.firmar(con, de_id, certificado)
    xml = _xml(con, de_id)
    assert xml.count("<Signature xmlns") == 1 and xml.count("<gCamFuFD>") == 1


def test_firmar_sin_certificado(con):
    de_id = _emitir(con)
    with pytest.raises(fe.ErrorFE, match="ARANDUKA_FE_CERT_P12"):
        fe.firmar(con, de_id)


def test_certificado_desde_entorno(monkeypatch):
    monkeypatch.setenv("ARANDUKA_FE_CERT_P12", base64.b64encode(_p12("abc")).decode())
    monkeypatch.setenv("ARANDUKA_FE_CERT_PASS", "abc")
    cert, key = fe.cargar_certificado()
    assert "BEGIN CERTIFICATE" in cert and "PRIVATE KEY" in key
    monkeypatch.setenv("ARANDUKA_FE_CERT_PASS", "otra")
    with pytest.raises(fe.ErrorFE, match="contraseña"):
        fe.cargar_certificado()


RESP_OK = """<env:Envelope xmlns:env="http://www.w3.org/2003/05/soap-envelope"><env:Body>
<ns2:rRetEnviDe xmlns:ns2="http://ekuatia.set.gov.py/sifen/xsd"><ns2:rProtDe>
<ns2:dEstRes>Aprobado</ns2:dEstRes><ns2:dProtAut>123456789</ns2:dProtAut>
<ns2:gResProc><ns2:dCodRes>0260</ns2:dCodRes><ns2:dMsgRes>Autorización del DE satisfactoria</ns2:dMsgRes></ns2:gResProc>
</ns2:rProtDe></ns2:rRetEnviDe></env:Body></env:Envelope>"""

RESP_RECHAZO = RESP_OK.replace("Aprobado", "Rechazado").replace("0260", "1000") \
    .replace("Autorización del DE satisfactoria", "CDC no corresponde con las informaciones del XML")


def _transmisor(certificado, respuesta, enviados):
    t = fe.TransmisorSIFEN("test", certificado=certificado)

    def _post(sobre, url=None):
        enviados.append(sobre)
        return respuesta
    t._post = _post
    return t


def test_transmitir_firma_y_aprueba(con, certificado):
    de_id = _emitir(con)
    enviados = []
    r = fe.transmitir(con, de_id, _transmisor(certificado, RESP_OK, enviados))
    assert r["estado"] == "APROBADO" and r["respuesta"]["protocolo"] == "123456789"
    sobre = enviados[0]
    assert "<rEnviDe" in sobre and f"<dId>{de_id}</dId>" in sobre
    assert "<?xml" not in sobre and "<Signature" in sobre
    fila = con.execute("SELECT estado, respuesta FROM documento_electronico WHERE id = ?",
                       (de_id,)).fetchone()
    assert fila["estado"] == "APROBADO"
    assert json.loads(fila["respuesta"])["codigo"] == "0260"


def test_transmitir_rechazo_permite_reintentar(con, certificado):
    de_id = _emitir(con)
    r = fe.transmitir(con, de_id, _transmisor(certificado, RESP_RECHAZO, []))
    assert r["estado"] == "RECHAZADO"
    assert "CDC no corresponde" in r["respuesta"]["mensaje"]
    r2 = fe.transmitir(con, de_id, _transmisor(certificado, RESP_OK, []))
    assert r2["estado"] == "APROBADO"


def test_respuesta_inesperada_no_cambia_estado(con, certificado):
    de_id = _emitir(con)
    with pytest.raises(fe.ErrorFE, match="inesperada"):
        fe.transmitir(con, de_id, _transmisor(certificado, "<html>error</html>", []))
    fila = con.execute("SELECT estado FROM documento_electronico WHERE id = ?",
                       (de_id,)).fetchone()
    assert fila["estado"] == "GENERADO"


def test_sin_certificado_sigue_simulado(con):
    assert isinstance(fe.transmisor_por_defecto(con), fe.TransmisorSimulado)


# ---------------- eventos (cancelación / inutilización) ----------------
RESP_EVENTO_OK = """<env:Envelope xmlns:env="http://www.w3.org/2003/05/soap-envelope"><env:Body>
<ns2:rRetEnviEventoDe xmlns:ns2="http://ekuatia.set.gov.py/sifen/xsd"><ns2:gResProcEVe>
<ns2:dEstRes>Aprobado</ns2:dEstRes><ns2:dProtAut>987654</ns2:dProtAut><ns2:id>1</ns2:id>
<ns2:gResProc><ns2:dCodRes>0600</ns2:dCodRes><ns2:dMsgRes>Evento registrado correctamente</ns2:dMsgRes></ns2:gResProc>
</ns2:gResProcEVe></ns2:rRetEnviEventoDe></env:Body></env:Envelope>"""
RESP_EVENTO_RECHAZO = RESP_EVENTO_OK.replace("Aprobado", "Rechazado") \
    .replace("Evento registrado correctamente", "Plazo de cancelación vencido")


def test_firmar_evento_verificable(certificado):
    from signxml import XMLVerifier
    xml = fe.firmar_evento(fe.evento_cancelacion("0" * 44, "error de carga"), *certificado)
    assert xml.index("</rEve>") < xml.index("<Signature") < xml.index("</rGesEve>")
    assert 'URI="#1"' in xml
    XMLVerifier().verify(xml.encode(), x509_cert=certificado[0])


def test_motivo_de_evento_corto():
    with pytest.raises(fe.ErrorFE, match="entre 5 y 500"):
        fe.evento_cancelacion("0" * 44, "no")


def test_cancelar_en_la_set(con, certificado):
    de_id = _emitir(con)
    fe.transmitir(con, de_id, _transmisor(certificado, RESP_OK, []))
    enviados = []
    t = _transmisor(certificado, RESP_EVENTO_OK, enviados)
    r = fe.cancelar(con, de_id, "error en el monto", transmisor=t)
    assert r["estado"] == "CANCELADO" and r["respuesta"]["protocolo"] == "987654"
    sobre = enviados[0]
    assert "<rEnviEventoDe" in sobre and "<rGeVeCan>" in sobre and "<Signature" in sobre


def test_cancelacion_rechazada_no_cambia_estado(con, certificado):
    de_id = _emitir(con)
    fe.transmitir(con, de_id, _transmisor(certificado, RESP_OK, []))
    with pytest.raises(fe.ErrorFE, match="Plazo de cancelación vencido"):
        fe.cancelar(con, de_id, "error en el monto",
                    transmisor=_transmisor(certificado, RESP_EVENTO_RECHAZO, []))
    estado = con.execute("SELECT estado FROM documento_electronico WHERE id = ?",
                         (de_id,)).fetchone()["estado"]
    assert estado == "APROBADO"


def test_cancelar_sin_certificado_es_local(con):
    de_id = _emitir(con)
    fe.transmitir(con, de_id)
    assert fe.cancelar(con, de_id, "prueba local")["estado"] == "CANCELADO"


def test_inutilizar_rango(con, certificado):
    rechazado = _emitir(con)
    fe.transmitir(con, rechazado, _transmisor(certificado, RESP_RECHAZO, []))
    aprobado = _emitir(con)
    fe.transmitir(con, aprobado, _transmisor(certificado, RESP_OK, []))
    num = lambda i: int(con.execute("SELECT numero FROM documento_electronico WHERE id = ?",
                                    (i,)).fetchone()["numero"])
    t = _transmisor(certificado, RESP_EVENTO_OK, [])
    with pytest.raises(fe.ErrorFE, match="ya tienen un DE"):
        fe.inutilizar(con, "01", num(rechazado), num(aprobado), "salto de numeración", transmisor=t)
    enviados = []
    r = fe.inutilizar(con, "01", num(rechazado), num(rechazado), "rechazado por la SET",
                      transmisor=_transmisor(certificado, RESP_EVENTO_OK, enviados))
    assert r["inutilizados"] == [rechazado] and "<rGeVeInu>" in enviados[0]
    estado = con.execute("SELECT estado FROM documento_electronico WHERE id = ?",
                         (rechazado,)).fetchone()["estado"]
    assert estado == "INUTILIZADO"
