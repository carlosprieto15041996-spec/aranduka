"""Guía técnica SIFEN (dic. 2026): XML recibido, CDC único, plazos de eventos,
KuDE y autofactura."""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import config, facturacion_electronica as fe, facturas, sifen_recibidos as sr
from contabilidad import terceros
from contabilidad.facturas import ErrorFactura, Item

pytest.importorskip("lxml.etree")


@pytest.fixture(autouse=True)
def _sin_cert(monkeypatch):
    monkeypatch.delenv("ARANDUKA_FE_CERT_P12", raising=False)


def _xml_recibido(cdc, ruc_rec="80012345", dv_rec="0", ns=True):
    xmlns = ' xmlns="http://ekuatia.set.gov.py/sifen/xsd"' if ns else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rDE{xmlns}><dVerFor>150</dVerFor><DE Id="{cdc}">
<gOpeDE><iTipEmi>1</iTipEmi><dCodSeg>987654321</dCodSeg></gOpeDE>
<gTimb><iTiDE>1</iTiDE><dNumTim>16543210</dNumTim><dEst>001</dEst><dPunExp>001</dPunExp>
<dNumDoc>0001450</dNumDoc><dFeIniT>2026-01-01</dFeIniT></gTimb>
<gDatGralOpe><dFeEmiDE>2026-12-01T14:30:00</dFeEmiDE>
<gEmis><dRucEm>80098765</dRucEm><dDVEmi>9</dDVEmi><dNomEmi>PROVEEDOR S.A.</dNomEmi></gEmis>
<gDatRec><iNatRec>1</iNatRec><dRucRec>{ruc_rec}</dRucRec><dDVRec>{dv_rec}</dDVRec><dNomRec>NOSOTROS SA</dNomRec></gDatRec>
</gDatGralOpe>
<gDtipDE><gCamCond><iCondOpe>2</iCondOpe></gCamCond>
<gCamItem><dDesProSer>SERVICIO DE CONSULTORÍA</dDesProSer><dCantProSer>1</dCantProSer>
<gValorItem><dPUniProSer>11000000</dPUniProSer></gValorItem>
<gCamIVA><iAfecIVA>1</iAfecIVA><dTasaIVA>10</dTasaIVA></gCamIVA></gCamItem></gDtipDE>
<gTotSub><dSubExe>0</dSubExe><dSub5>0</dSub5><dSub10>11000000</dSub10><dTotGralOpe>11000000</dTotGralOpe>
<dIVA5>0</dIVA5><dIVA10>1000000</dIVA10><dTotIVA>1000000</dTotIVA></gTotSub>
</DE></rDE>""".encode()


def _cdc(num="0001450"):
    return fe.generar_cdc("01", "80098765", "9", "001", "001", num, "2", "2026-12-01", "1",
                          "987654321")


# ---------------------------------------------------------------- XML recibido
def test_lee_el_xml_recibido():
    d = sr.leer_xml(_xml_recibido(_cdc()))
    assert d["cdc"] == _cdc() and d["numero"] == "001-001-0001450"
    assert d["timbrado"] == "16543210" and d["fecha"] == "2026-12-01"
    assert d["ruc_emisor"] == "80098765-9" and d["condicion"] == "CREDITO"
    assert d["total"] == 11_000_000 and d["iva_10"] == 1_000_000 and d["gravado_10"] == 10_000_000
    assert d["items"][0]["iva_tasa"] == 0.10
    assert sr.leer_xml(_xml_recibido(_cdc(), ns=False))["cdc"] == _cdc()   # sin namespace


def test_xml_invalido_o_cdc_mal():
    with pytest.raises(sr.ErrorSifenRecibido):
        sr.leer_xml(b"no es xml")
    malo = _cdc()[:-1] + str((int(_cdc()[-1]) + 1) % 10)
    with pytest.raises(sr.ErrorSifenRecibido, match="CDC"):
        sr.leer_xml(_xml_recibido(malo))
    # sin entidades externas (XXE)
    xxe = (b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
           b'<rDE><DE Id="1">&x;</DE></rDE>')
    with pytest.raises(sr.ErrorSifenRecibido):
        sr.leer_xml(xxe)


def test_borrador_controla_receptor_y_duplicado(con):
    b = sr.borrador_compra(con, _xml_recibido(_cdc()), "80012345-0")
    assert b["confianza"] == 1.0 and any("e-Kuatia" in a for a in b["revisar"])
    with pytest.raises(sr.ErrorSifenRecibido, match="otro RUC"):
        sr.borrador_compra(con, _xml_recibido(_cdc(), ruc_rec="80055555", dv_rec="4"), "80012345-0")
    with pytest.raises(sr.ErrorSifenRecibido, match="misma empresa"):
        sr.borrador_compra(con, _xml_recibido(_cdc()), "80098765-9")
    # una vez cargada, el mismo CDC no entra de nuevo
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor SA", nif="80098765-9")
    facturas.registrar(con, "COMPRA", prov, "001-001-0001450", "2026-12-01",
                       [Item("Consultoría", 11_000_000, 1, 0.10)], cdc=_cdc(), cuenta="6000")
    with pytest.raises(sr.ErrorSifenRecibido, match="ya está cargado"):
        sr.borrador_compra(con, _xml_recibido(_cdc()), "80012345-0")
    with pytest.raises(ErrorFactura, match="ya está cargado"):
        facturas.registrar(con, "COMPRA", prov, "001-001-0009999", "2026-12-01",
                           [Item("Otra", 110_000, 1, 0.10)], cdc=_cdc(), cuenta="6000")
    # la glosa del asiento lleva la referencia al CDC
    f = con.execute("SELECT asiento_id FROM factura WHERE cdc = ?", (_cdc(),)).fetchone()
    concepto = con.execute("SELECT concepto FROM asiento WHERE id = ?", (f["asiento_id"],)).fetchone()
    assert _cdc()[-8:] in concepto["concepto"]


# ---------------------------------------------------------------- eventos del receptor
def _compra_con_cdc(con, fecha="2026-12-01"):
    config.set(con, "fe_ruc", "80012345")
    config.set(con, "fe_dv", "0")
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor SA", nif="80098765-9")
    return facturas.registrar(con, "COMPRA", prov, "001-001-0001450", fecha,
                              [Item("Consultoría", 11_000_000, 1, 0.10)], cdc=_cdc(),
                              cuenta="6000")


def test_eventos_del_receptor_y_plazo(con):
    fid = _compra_con_cdc(con)
    r = sr.evento_receptor(con, fid, "conformidad", hoy=date(2026, 12, 10))
    assert r["respuesta"]["estado"] == "APROBADO"
    ev = con.execute("SELECT evento_sifen FROM factura WHERE id = ?", (fid,)).fetchone()
    assert ev["evento_sifen"].startswith("CONFORMIDAD")
    with pytest.raises(sr.ErrorSifenRecibido, match="motivo"):
        sr.evento_receptor(con, fid, "DISCONFORMIDAD", hoy=date(2026, 12, 10))
    with pytest.raises(sr.ErrorSifenRecibido, match="45"):
        sr.evento_receptor(con, fid, "DISCONFORMIDAD", "Precio mal facturado",
                           hoy=date(2027, 2, 1))
    # el desconocimiento no tiene ese plazo
    sr.evento_receptor(con, fid, "DESCONOCIMIENTO", "Nunca compramos a este proveedor",
                       hoy=date(2027, 2, 1))


def test_xml_de_los_eventos_del_receptor():
    d = {"cdc": _cdc(), "fecha": "2026-12-01", "ruc_propio": "80012345-0",
         "nombre_propio": "NOSOTROS SA"}
    assert "<rGeVeConf>" in sr.evento_xml("CONFORMIDAD", d)
    assert "<rGeVeDisconf>" in sr.evento_xml("DISCONFORMIDAD", d, "Monto equivocado")
    x = sr.evento_xml("DESCONOCIMIENTO", d, "Operación inexistente")
    assert "<rGeVeDescon>" in x and "<dRucRec>80012345</dRucRec>" in x


# ---------------------------------------------------------------- plazos del emisor
def test_cancelacion_solo_dentro_de_48_horas():
    class _DE(dict):
        def keys(self):
            return super().keys()
    reciente = _DE(aprobado_en=(datetime.now() - timedelta(hours=10)).isoformat(), creado_en=None)
    viejo = _DE(aprobado_en=(datetime.now() - timedelta(hours=60)).isoformat(), creado_en=None)
    assert fe.horas_desde_aprobacion(reciente) < 48 < fe.horas_desde_aprobacion(viejo)


def test_cancelar_fuera_de_plazo_pide_nota_de_credito(con):
    from test_fe_xml import EMISOR
    for k, v in EMISOR.items():
        config.set(con, k, v)
    de_id = fe.emitir(con, items=[{"descripcion": "X", "precio_unitario": 110_000}])
    fe.transmitir(con, de_id)
    viejo = (datetime.now() - timedelta(hours=72)).isoformat(timespec="seconds")
    con.execute("UPDATE documento_electronico SET aprobado_en = ? WHERE id = ?", (viejo, de_id))
    with pytest.raises(fe.ErrorFE, match="nota\\s+de crédito"):
        fe.cancelar(con, de_id, "Error en el precio")
    con.execute("UPDATE documento_electronico SET aprobado_en = ? WHERE id = ?",
                (datetime.now().isoformat(timespec="seconds"), de_id))
    assert fe.cancelar(con, de_id, "Error en el precio")["estado"] == "CANCELADO"


def test_aviso_de_plazo_de_inutilizacion():
    assert fe.aviso_plazo_inutilizacion(["2026-11-20"], hoy=date(2026, 12, 10)) is None
    aviso = fe.aviso_plazo_inutilizacion(["2026-11-20"], hoy=date(2026, 12, 20))
    assert aviso and "2026-12-15" in aviso
    assert fe.aviso_plazo_inutilizacion([], hoy=date(2026, 12, 20)) is None


# ---------------------------------------------------------------- KuDE y autofactura
def test_kude_con_leyenda_cdc_en_grupos_e_iva(con):
    from test_fe_xml import EMISOR
    for k, v in EMISOR.items():
        config.set(con, k, v)
    de_id = fe.emitir(con, items=[{"descripcion": "X", "precio_unitario": 110_000}])
    html = fe.kude_html(con, de_id)
    cdc = con.execute("SELECT cdc FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()["cdc"]
    assert "KuDE de Factura electrónica" in html
    assert " ".join(cdc[i:i + 4] for i in range(0, 44, 4)) in html
    assert "Liquidación del IVA" in html and "10,000" in html


def test_autofactura_con_datos_del_vendedor(con):
    from test_fe_xml import EMISOR
    for k, v in EMISOR.items():
        config.set(con, k, v)
    with pytest.raises(fe.ErrorFE, match="vendedor"):
        fe.emitir(con, tipo_de="04", items=[{"descripcion": "Mandioca", "precio_unitario": 50_000,
                                             "iva": 0}])
    de_id = fe.emitir(con, tipo_de="04",
                      items=[{"descripcion": "Mandioca", "precio_unitario": 50_000, "iva": 0}],
                      vendedor={"nombre": "Juan Pérez", "ci": "1.234.567"})
    de = con.execute("SELECT xml, ruc_receptor FROM documento_electronico WHERE id = ?",
                     (de_id,)).fetchone()
    assert "<gCamAE>" in de["xml"] and "<dNumIDVen>1234567</dNumIDVen>" in de["xml"]
    assert "<gCamFE>" not in de["xml"]
    assert de["ruc_receptor"].startswith(config.get(con, "fe_ruc"))   # receptor = el emisor
