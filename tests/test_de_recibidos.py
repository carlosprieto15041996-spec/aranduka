"""Documentos electrónicos recibidos (Guía técnica SIFEN 2026, sección 4) y
plazo de cancelación / KuDE del emisor (secciones 2.3 y 3.2)."""
from datetime import datetime, timedelta

import pytest

from contabilidad import config, de_recibidos as dr, facturacion_electronica as fe
from contabilidad.facturacion_electronica import ErrorFE

MI_RUC = "80055555"


@pytest.fixture(autouse=True)
def _sin_cert(monkeypatch):
    monkeypatch.delenv("ARANDUKA_FE_CERT_P12", raising=False)


def _xml_de_proveedor(con, ruc_receptor=MI_RUC):
    """Genera con el propio emisor del sistema un DE 'del proveedor' y después
    pasa la empresa a ser el receptor."""
    config.set(con, "fe_ruc", "80011111")
    config.set(con, "fe_dv", "2")
    config.set(con, "fe_razon_social", "Distribuidora Sur SA")
    de_id = fe.emitir(con, items=[
        {"descripcion": "Resma A4", "cantidad": 2, "precio_unitario": 55_000, "iva": 0.10},
        {"descripcion": "Libro", "cantidad": 1, "precio_unitario": 100_000, "iva": 0},
    ], ruc_receptor=f"{ruc_receptor}-7", nombre_receptor="MI EMPRESA SA",
        fecha_emision="2026-11-20")
    xml = con.execute("SELECT xml FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()["xml"]
    config.set(con, "fe_ruc", MI_RUC)
    config.set(con, "fe_dv", "7")
    config.set(con, "fe_razon_social", "MI EMPRESA SA")
    return xml


def test_leer_xml_extrae_cdc_emisor_e_items(con):
    d = dr.leer_xml(_xml_de_proveedor(con))
    assert fe.validar_cdc(d["cdc"]) and d["tipo_de"] == "01"
    assert d["ruc_emisor"] == "80011111" and d["nombre_emisor"] == "Distribuidora Sur SA"
    assert d["ruc_receptor"] == MI_RUC
    assert d["total"] == 210_000 and d["iva10"] == 10_000
    assert [i["iva_tasa"] for i in d["items"]] == [0.10, 0.0]


def test_rechaza_doctype_y_cdc_invalido():
    with pytest.raises(ErrorFE, match="DOCTYPE"):
        dr.leer_xml('<!DOCTYPE x [<!ENTITY a "b">]><rDE><DE Id="1"/></rDE>')
    with pytest.raises(ErrorFE, match="CDC"):
        dr.leer_xml('<rDE><DE Id="0180011111"/></rDE>')


def test_importar_controla_receptor_y_duplicado(con):
    xml = _xml_de_proveedor(con)
    r = dr.importar_xml(con, xml)
    assert r["items"] == 2
    with pytest.raises(ErrorFE, match="ya se importó"):
        dr.importar_xml(con, xml)
    otro = _xml_de_proveedor(con, ruc_receptor="80099999")
    with pytest.raises(ErrorFE, match="otro RUC"):
        dr.importar_xml(con, otro)


def test_registrar_compra_desde_el_xml(con):
    rid = dr.importar_xml(con, _xml_de_proveedor(con))["id"]
    res = dr.registrar_compra(con, rid)
    assert res["aviso"] is None
    f = con.execute("SELECT * FROM factura WHERE id = ?", (res["factura_id"],)).fetchone()
    assert f["tipo"] == "COMPRA" and f["total"] == 210_000 and f["fecha"] == "2026-11-20"
    assert f["iva_10"] == 10_000 and f["exento"] == 100_000
    prov = con.execute("SELECT * FROM tercero WHERE id = ?", (f["tercero_id"],)).fetchone()
    assert prov["nif"] == "80011111-2"
    with pytest.raises(ErrorFE, match="ya está registrado"):
        dr.registrar_compra(con, rid)
    # borrar la compra no borra el XML guardado
    from contabilidad import facturas
    facturas.eliminar(con, res["factura_id"])
    assert dr.listar(con)[0]["factura_id"] is None


def test_eventos_del_receptor(con):
    rid = dr.importar_xml(con, _xml_de_proveedor(con))["id"]
    xml = dr.evento_desconocimiento("0" * 44, "2026-11-20", "2026-11-21", MI_RUC, "7",
                                    "MI EMPRESA SA", "nunca compramos esto")
    assert "<rGeVeDescon>" in xml and "<dRucRec>80055555</dRucRec>" in xml
    r = dr.enviar_evento(con, rid, "DESCONOCIMIENTO", motivo="nunca compramos esto")
    assert r["evento"] == "DESCONOCIMIENTO"
    with pytest.raises(ErrorFE, match="Ya se envió"):
        dr.enviar_evento(con, rid, "CONFORMIDAD")
    with pytest.raises(ErrorFE, match="desconocimiento"):
        dr.registrar_compra(con, rid)
    assert "<iTipConf>1</iTipConf>" in dr.evento_conformidad("0" * 44, "2026-11-21")
    assert "<mOtEve>precio mal</mOtEve>" in dr.evento_disconformidad("0" * 44, "precio mal")


def test_verificar_sin_certificado_no_cambia_el_estado(con):
    rid = dr.importar_xml(con, _xml_de_proveedor(con))["id"]
    r = dr.verificar(con, rid)
    assert r["estado_sifen"] == "SIN_VERIFICAR"
    assert r["consulta_publica"].startswith("https://ekuatia.set.gov.py/consultas/qr")


def test_cancelar_factura_despues_de_48_horas(con):
    de_id = fe.emitir(con, items=[{"descripcion": "x", "cantidad": 1,
                                   "precio_unitario": 11_000, "iva": 0.10}])
    fe.transmitir(con, de_id)
    assert con.execute("SELECT aprobado_en FROM documento_electronico WHERE id = ?",
                       (de_id,)).fetchone()["aprobado_en"]
    hace_3_dias = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S")
    con.execute("UPDATE documento_electronico SET aprobado_en = ? WHERE id = ?", (hace_3_dias, de_id))
    con.commit()
    with pytest.raises(ErrorFE, match="nota de crédito"):
        fe.cancelar(con, de_id, "error en el monto")


def test_kude_con_cdc_en_grupos_e_iva(con):
    de_id = fe.emitir(con, items=[{"descripcion": "x", "cantidad": 1,
                                   "precio_unitario": 11_000, "iva": 0.10}])
    h = fe.kude_html(con, de_id)
    cdc = con.execute("SELECT cdc FROM documento_electronico WHERE id = ?", (de_id,)).fetchone()["cdc"]
    assert " ".join(cdc[i:i + 4] for i in range(0, 44, 4)) in h
    assert "KuDE de Factura electrónica" in h and "Liquidación del IVA" in h
