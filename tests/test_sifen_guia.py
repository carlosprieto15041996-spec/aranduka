"""Guía técnica SIFEN (dic. 2026): CDC único en facturas, XML recibido desde
"Cargar por foto", plazo de inutilización y autofactura."""
from datetime import date

import pytest

from contabilidad import config, de_recibidos as dr, facturacion_electronica as fe, facturas
from contabilidad import terceros
from contabilidad.facturacion_electronica import ErrorFE
from contabilidad.facturas import ErrorFactura, Item


@pytest.fixture(autouse=True)
def _sin_cert(monkeypatch):
    monkeypatch.delenv("ARANDUKA_FE_CERT_P12", raising=False)


def _cdc(num="0001450"):
    return fe.generar_cdc("01", "80098765", "9", "001", "001", num, "2", "2026-12-01", "1",
                          "987654321")


def _xml_recibido(cdc, ruc_rec="80012345", dv_rec="0", ns=True):
    xmlns = ' xmlns="http://ekuatia.set.gov.py/sifen/xsd"' if ns else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rDE{xmlns}><dVerFor>150</dVerFor><DE Id="{cdc}">
<gTimb><iTiDE>1</iTiDE><dNumTim>16543210</dNumTim><dEst>001</dEst><dPunExp>001</dPunExp>
<dNumDoc>0001450</dNumDoc></gTimb>
<gDatGralOpe><dFeEmiDE>2026-12-01T14:30:00</dFeEmiDE>
<gEmis><dRucEm>80098765</dRucEm><dDVEmi>9</dDVEmi><dNomEmi>PROVEEDOR S.A.</dNomEmi></gEmis>
<gDatRec><dRucRec>{ruc_rec}</dRucRec><dDVRec>{dv_rec}</dDVRec><dNomRec>NOSOTROS SA</dNomRec></gDatRec>
</gDatGralOpe>
<gDtipDE><gCamCond><iCondOpe>2</iCondOpe></gCamCond>
<gCamItem><dDesProSer>SERVICIO DE CONSULTORÍA</dDesProSer><dCantProSer>1</dCantProSer>
<gValorItem><dPUniProSer>11000000</dPUniProSer></gValorItem>
<gCamIVA><iAfecIVA>1</iAfecIVA><dTasaIVA>10</dTasaIVA></gCamIVA></gCamItem></gDtipDE>
<gTotSub><dTotGralOpe>11000000</dTotGralOpe><dIVA5>0</dIVA5><dIVA10>1000000</dIVA10></gTotSub>
</DE></rDE>"""


@pytest.fixture
def nosotros(con):
    config.set(con, "fe_ruc", "80012345")
    config.set(con, "fe_dv", "0")
    return con


def test_cdc_unico_y_glosa_del_asiento(con):
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor SA", nif="80098765-9")
    facturas.registrar(con, "COMPRA", prov, "001-001-0001450", "2026-12-01",
                       [Item("Consultoría", 11_000_000, 1, 0.10)], cdc=_cdc(), cuenta="6000")
    with pytest.raises(ErrorFactura, match="ya está cargado"):
        facturas.registrar(con, "COMPRA", prov, "001-001-0009999", "2026-12-01",
                           [Item("Otra", 110_000, 1, 0.10)], cdc=_cdc(), cuenta="6000")
    with pytest.raises(ErrorFactura, match="CDC no es válido"):
        facturas.registrar(con, "COMPRA", prov, "001-001-0009998", "2026-12-01",
                           [Item("Otra", 110_000, 1, 0.10)], cdc="1" * 44, cuenta="6000")
    f = con.execute("SELECT asiento_id FROM factura WHERE cdc = ?", (_cdc(),)).fetchone()
    concepto = con.execute("SELECT concepto FROM asiento WHERE id = ?", (f["asiento_id"],)).fetchone()
    assert _cdc()[-8:] in concepto["concepto"]


def test_borrador_desde_xml_controla_y_vincula(nosotros):
    con = nosotros
    b = dr.borrador_compra(con, _xml_recibido(_cdc()))
    assert b["cdc"] == _cdc() and b["numero"] == "001-001-0001450" and b["fecha"] == "2026-12-01"
    assert b["ruc"] == "80098765-9" and b["confianza"] == 1.0 and b["condicion"] == "CREDITO"
    assert any("firma digital" in a for a in b["revisar"])
    # quedó guardado en recibidas; leerlo otra vez no falla por duplicado
    assert con.execute("SELECT COUNT(*) AS n FROM de_recibido").fetchone()["n"] == 1
    dr.borrador_compra(con, _xml_recibido(_cdc(), ns=False))
    with pytest.raises(ErrorFE, match="otro RUC"):
        dr.borrador_compra(con, _xml_recibido(_cdc("0001451"), ruc_rec="80055555", dv_rec="4"))
    # al registrar la compra con ese CDC, recibidas queda vinculada y no se carga dos veces
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor SA", nif="80098765-9")
    fid = facturas.registrar(con, "COMPRA", prov, b["numero"], b["fecha"],
                             [Item(i["descripcion"], i["precio_unitario"], i["cantidad"], i["iva_tasa"])
                              for i in b["items"]], cdc=b["cdc"], cuenta="6000")
    assert con.execute("SELECT factura_id FROM de_recibido WHERE cdc = ?",
                       (_cdc(),)).fetchone()["factura_id"] == fid
    with pytest.raises(ErrorFE, match="ya está cargado"):
        dr.borrador_compra(con, _xml_recibido(_cdc()))


def test_borrador_rechaza_lo_emitido_por_la_misma_empresa(con):
    config.set(con, "fe_ruc", "80098765")
    with pytest.raises(ErrorFE, match="misma empresa"):
        dr.borrador_compra(con, _xml_recibido(_cdc()))


def test_aviso_de_plazo_de_inutilizacion():
    assert fe.aviso_plazo_inutilizacion(["2026-11-20"], hoy=date(2026, 12, 10)) is None
    aviso = fe.aviso_plazo_inutilizacion(["2026-11-20"], hoy=date(2026, 12, 20))
    assert aviso and "2026-12-15" in aviso
    assert fe.aviso_plazo_inutilizacion(["2026-12-03"], hoy=date(2027, 1, 16))
    assert fe.aviso_plazo_inutilizacion([], hoy=date(2026, 12, 20)) is None


def test_autofactura_con_datos_del_vendedor(con):
    from test_fe_xml import EMISOR
    for k, v in EMISOR.items():
        config.set(con, k, v)
    with pytest.raises(ErrorFE, match="vendedor"):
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


def test_nota_de_remision_sin_montos_y_evento_registrado(con):
    from test_fe_xml import EMISOR
    for k, v in EMISOR.items():
        config.set(con, k, v)
    with pytest.raises(fe.ErrorFE, match="remisión"):
        fe.emitir(con, tipo_de="07", items=[{"descripcion": "Cemento", "cantidad": 200}])
    rem = {"transporte": {"inicio": "2026-12-01"}, "entrega": {"direccion": "Ruta 2 km 132"},
           "vehiculo": {"chapa": "AAAB123"},
           "transportista": {"chofer": "Carlos Martínez", "ci_chofer": "2345678"}}
    de_id = fe.emitir(con, tipo_de="07", items=[{"descripcion": "Cemento", "cantidad": 200}],
                      ruc_receptor="80012345-0", nombre_receptor="Cliente SA", remision=rem)
    de = con.execute("SELECT * FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()
    assert "<gCamNRE>" in de["xml"] and "<gTransp>" in de["xml"]
    assert "<gTotSub>" not in de["xml"] and "<gCamIVA>" not in de["xml"] and de["total"] == 0
    assert "dTotGralOpe=0" in fe.qr_data(con, de)["url"]
    fe.transmitir(con, de_id)
    fe.cancelar(con, de_id, "Traslado no realizado")
    ev = fe.eventos_enviados(con, de["cdc"])
    assert ev and ev[0]["tipo"] == "CANCELACION"
