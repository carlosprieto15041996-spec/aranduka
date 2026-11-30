"""SIFEN caído o respuesta perdida: la venta no se pierde, el DE queda
pendiente, se reintenta y, antes de reenviar, se le pregunta a la SET si ya
lo tenía (consulta por CDC)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import config, facturacion_electronica as fe, facturas, terceros
from contabilidad.facturas import Item

pytest.importorskip("signxml")

from test_fe_firma import RESP_OK, RESP_RECHAZO, _p12          # noqa: E402
from test_fe_xml import EMISOR                                   # noqa: E402


@pytest.fixture(scope="module")
def certificado():
    return fe.cargar_certificado(_p12(), "secreto")


@pytest.fixture(autouse=True)
def _sin_cert_en_entorno(monkeypatch):
    monkeypatch.delenv("ARANDUKA_FE_CERT_P12", raising=False)
    monkeypatch.delenv("ARANDUKA_FE_CERT_PASS", raising=False)


RESP_CONS_ENCONTRADO = """<env:Envelope xmlns:env="http://www.w3.org/2003/05/soap-envelope"><env:Body>
<ns2:rEnviConsDeResponse xmlns:ns2="http://ekuatia.set.gov.py/sifen/xsd">
<ns2:dFecProc>2026-10-14T10:00:00-03:00</ns2:dFecProc><ns2:dCodRes>0422</ns2:dCodRes>
<ns2:dMsgRes>CDC encontrado</ns2:dMsgRes>
<ns2:xContenDE>&lt;rContDe&gt;&lt;dProtAut&gt;555666777&lt;/dProtAut&gt;&lt;/rContDe&gt;</ns2:xContenDE>
</ns2:rEnviConsDeResponse></env:Body></env:Envelope>"""
RESP_CONS_NO_EXISTE = RESP_CONS_ENCONTRADO.replace("0422", "0420") \
    .replace("CDC encontrado", "Documento No Existe en SIFEN o ha sido Rechazado") \
    .replace(RESP_CONS_ENCONTRADO[RESP_CONS_ENCONTRADO.index("<ns2:xContenDE>"):
                                  RESP_CONS_ENCONTRADO.index("</ns2:rEnviConsDeResponse>")], "")
RESP_DUPLICADO = RESP_RECHAZO.replace("1000", "1001").replace(
    "CDC no corresponde con las informaciones del XML", "CDC duplicado")


class Red:
    """Transmisor SIFEN con la red simulada: `respuestas` por URL (lista que
    se consume; una excepción se lanza)."""

    def __init__(self, certificado, **respuestas):
        self.t = fe.TransmisorSIFEN("test", certificado=certificado)
        self.cola = {k: list(v) for k, v in respuestas.items()}
        self.urls = []
        self.t._post = self._post

    def _post(self, sobre, url=None):
        clave = "consulta" if "rEnviConsDeRequest" in sobre else "envio"
        self.urls.append(clave)
        r = self.cola[clave].pop(0)
        if isinstance(r, Exception):
            raise r
        return r


CAIDO = fe.ErrorConexionSIFEN("No se pudo conectar con SIFEN: timed out")


def _emitir(con):
    return fe.emitir(con, items=[{"descripcion": "Servicio", "cantidad": 1,
                                  "precio_unitario": 1_100_000, "iva": 0.10}],
                     ruc_receptor="80012345-6", nombre_receptor="Cliente SA")


def _de(con, de_id):
    f = con.execute("SELECT estado, respuesta, xml FROM documento_electronico WHERE id = ?",
                    (de_id,)).fetchone()
    return f["estado"], json.loads(f["respuesta"] or "{}"), f["xml"]


def test_sifen_caido_deja_el_de_firmado_y_pendiente(con, certificado):
    de_id = _emitir(con)
    red = Red(certificado, envio=[CAIDO])
    with pytest.raises(fe.DEPendiente):
        fe.transmitir(con, de_id, red.t)
    estado, resp, xml = _de(con, de_id)
    assert estado == "FIRMADO" and resp["pendiente"] is True and "timed out" in resp["error"]
    assert fe.digest_de(xml)                     # la firma no se tira: se reenvía la misma
    assert [d["id"] for d in fe.pendientes(con)] == [de_id]


def test_reintento_pregunta_antes_y_no_duplica(con, certificado):
    de_id = _emitir(con)
    with pytest.raises(fe.DEPendiente):
        fe.transmitir(con, de_id, Red(certificado, envio=[CAIDO]).t)
    digest = fe.digest_de(_de(con, de_id)[2])
    # el primer envío sí había llegado: la SET ya lo tiene aprobado
    red = Red(certificado, consulta=[RESP_CONS_ENCONTRADO])
    r = fe.transmitir(con, de_id, red.t)
    assert red.urls == ["consulta"]               # no lo reenvía
    assert r["estado"] == "APROBADO" and r["respuesta"]["protocolo"] == "555666777"
    assert fe.digest_de(_de(con, de_id)[2]) == digest
    assert fe.pendientes(con) == []


def test_reintento_si_no_llego_lo_envia(con, certificado):
    de_id = _emitir(con)
    with pytest.raises(fe.DEPendiente):
        fe.transmitir(con, de_id, Red(certificado, envio=[CAIDO]).t)
    red = Red(certificado, consulta=[RESP_CONS_NO_EXISTE], envio=[RESP_OK])
    assert fe.transmitir(con, de_id, red.t)["estado"] == "APROBADO"
    assert red.urls == ["consulta", "envio"]


def test_rechazo_por_cdc_duplicado_consulta(con, certificado):
    de_id = _emitir(con)
    red = Red(certificado, envio=[RESP_DUPLICADO], consulta=[RESP_CONS_ENCONTRADO])
    r = fe.transmitir(con, de_id, red.t)
    assert r["estado"] == "APROBADO" and red.urls == ["envio", "consulta"]


def test_reintentar_pendientes(con, certificado):
    a, b = _emitir(con), _emitir(con)
    for x in (a, b):
        with pytest.raises(fe.DEPendiente):
            fe.transmitir(con, x, Red(certificado, envio=[CAIDO]).t)
    red = Red(certificado, consulta=[RESP_CONS_NO_EXISTE, RESP_CONS_NO_EXISTE],
              envio=[RESP_OK, CAIDO])
    r = fe.reintentar_pendientes(con, red.t)
    assert r["aprobados"] == 1 and r["siguen_pendientes"] == 1 and r["rechazados"] == 0
    assert [d["id"] for d in fe.pendientes(con)] == [b]


def test_consultar_actualiza_estado(con, certificado):
    de_id = _emitir(con)
    r = fe.consultar(con, de_id, Red(certificado, consulta=[RESP_CONS_ENCONTRADO]).t)
    assert r["encontrado"] is True and _de(con, de_id)[0] == "APROBADO"
    otro = _emitir(con)
    r = fe.consultar(con, otro, Red(certificado, consulta=[RESP_CONS_NO_EXISTE]).t)
    assert r["encontrado"] is False and _de(con, otro)[0] == "GENERADO"


def test_venta_no_se_pierde_si_sifen_esta_caido(con, certificado, monkeypatch):
    for k, v in EMISOR.items():
        config.set(con, k, v)
    red = Red(certificado, envio=[CAIDO])
    monkeypatch.setattr(fe, "transmisor_por_defecto", lambda c: red.t)
    cli = terceros.crear(con, "CLIENTE", "Cliente SA", nif="80012345-6")
    fid = facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-10-14",
                             [Item("Servicio", 1_100_000, 1, 0.10)], emitir_de=True)
    f = facturas.obtener(con, fid)
    assert f["total"] == 1_100_000 and f["de_id"]
    estado, resp, _ = _de(con, f["de_id"])
    assert estado == "FIRMADO" and resp["pendiente"] is True


def test_sin_certificado_no_reintenta_en_simulado(con, certificado):
    de_id = _emitir(con)
    with pytest.raises(fe.DEPendiente):
        fe.transmitir(con, de_id, Red(certificado, envio=[CAIDO]).t)
    r = fe.reintentar_pendientes(con, fe.TransmisorSimulado())
    assert "motivo" in r and [d["id"] for d in fe.pendientes(con)] == [de_id]


# ---------------------------------------------------------------- por la API
@pytest.fixture
def api(control, monkeypatch, certificado):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    monkeypatch.setenv("ARANDUKA_CRON_TOKEN", "tok-cron")
    from contabilidad import empresas, seguridad
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    slug = empresas.crear(control, "Empresa A")["slug"]
    control.commit()
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        tok = cli.post("/auth/login", json={"usuario": "admin",
                                            "clave": "clave-larga-123"}).json()["token"]
        cli.h = {"Authorization": f"Bearer {tok}", "X-Empresa": slug}
        yield cli


def test_api_pendiente_y_reintento(api, certificado, monkeypatch):
    red = Red(certificado, envio=[CAIDO, RESP_OK], consulta=[RESP_CONS_NO_EXISTE])
    monkeypatch.setattr(fe, "transmisor_por_defecto", lambda c: red.t)
    r = api.post("/facturacion-electronica/emitir", headers=api.h, json={
        "items": [{"descripcion": "x", "cantidad": 1, "precio_unitario": 110000, "iva": 0.1}],
        "ruc_receptor": "80012345-6", "nombre_receptor": "Cli", "transmitir": True})
    assert r.status_code == 201, r.text
    de_id = r.json()["id"] if "id" in r.json() else r.json()["de_id"]
    p = api.get("/facturacion-electronica/pendientes", headers=api.h).json()
    assert [x["id"] for x in p] == [de_id]
    assert api.post("/cron/sifen").status_code == 401
    c = api.post("/cron/sifen", headers={"X-Cron-Token": "tok-cron"})
    assert c.status_code == 200, c.text
    (res,) = c.json()["empresas"].values()
    assert res["aprobados"] == 1
    assert api.get("/facturacion-electronica/pendientes", headers=api.h).json() == []
