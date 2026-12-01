"""XML del documento electrónico según el esquema siRecepDE v150 de SIFEN."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import config, facturacion_electronica as fe

lxml = pytest.importorskip("lxml.etree")
NS = "{http://ekuatia.set.gov.py/sifen/xsd}"

EMISOR = {
    "fe_timbrado_inicio": "2026-01-02", "fe_direccion": "Mcal. López 1234",
    "fe_departamento": "1", "fe_distrito": "1", "fe_distrito_desc": "ASUNCION (DISTRITO)",
    "fe_ciudad": "1", "fe_ciudad_desc": "ASUNCION (DISTRITO)", "fe_telefono": "021 123456",
    "fe_email": "admin@estudio.com.py, otro@estudio.com.py", "fe_actividad_codigo": "69201",
    "fe_actividad_desc": "Actividades de contabilidad", "fe_csc": "ABCD0000000000000000000000000000",
}


@pytest.fixture(autouse=True)
def _sin_cert(monkeypatch):
    monkeypatch.delenv("ARANDUKA_FE_CERT_P12", raising=False)


def _completar_emisor(con):
    for k, v in EMISOR.items():
        config.set(con, k, v)


def _raiz(con, de_id):
    xml = con.execute("SELECT xml FROM documento_electronico WHERE id = ?",
                      (de_id,)).fetchone()["xml"]
    return lxml.fromstring(xml.encode())


def _hijos(nodo):
    return [h.tag.replace(NS, "") for h in nodo]


def _txt(raiz, ruta):
    return raiz.find("/".join(NS + p for p in ruta.split("/"))).text


def test_estructura_y_orden_de_grupos(con):
    _completar_emisor(con)
    de_id = fe.emitir(con, items=[{"descripcion": "Servicio contable", "cantidad": 1,
                                   "precio_unitario": 1_100_000, "iva": 0.10}],
                      ruc_receptor="80012345-6", nombre_receptor="Cliente SA")
    raiz = _raiz(con, de_id)
    assert _hijos(raiz) == ["dVerFor", "DE"]
    de = raiz.find(NS + "DE")
    assert _hijos(de) == ["dDVId", "dFecFirma", "dSisFact", "gOpeDE", "gTimb",
                          "gDatGralOpe", "gDtipDE", "gTotSub"]
    gral = de.find(NS + "gDatGralOpe")
    assert _hijos(gral) == ["dFeEmiDE", "gOpeCom", "gEmis", "gDatRec"]
    assert len(gral.find(NS + "dFeEmiDE").text) == 19          # AAAA-MM-DDTHH:MM:SS
    assert _hijos(de.find(NS + "gTimb")) == ["iTiDE", "dDesTiDE", "dNumTim", "dEst",
                                             "dPunExp", "dNumDoc", "dFeIniT"]
    assert _txt(de, "gTimb/iTiDE") == "1"                       # sin cero a la izquierda
    emis = gral.find(NS + "gEmis")
    assert _txt(emis, "dDVEmi") == "0" and _txt(emis, "cDepEmi") == "1"
    assert _txt(emis, "dDesDepEmi") == "CAPITAL"
    assert _txt(emis, "dEmailE") == "admin@estudio.com.py"     # SIFEN no acepta varios
    assert _txt(emis, "gActEco/cActEco") == "69201"
    rec = gral.find(NS + "gDatRec")
    assert _txt(rec, "iNatRec") == "1" and _txt(rec, "iTiContRec") == "2"
    assert _txt(rec, "dRucRec") == "80012345" and _txt(rec, "dDVRec") == "6"
    assert _hijos(de.find(NS + "gDtipDE")) == ["gCamFE", "gCamCond", "gCamItem"]
    assert fe.faltantes_sifen(fe.emisor_config(con)) == []


def test_totales_iva_10_5_y_exento(con):
    items = [{"descripcion": "A", "cantidad": 2, "precio_unitario": 550_000, "iva": 0.10},
             {"descripcion": "B", "cantidad": 1, "precio_unitario": 210_000, "iva": 0.05},
             {"descripcion": "C", "cantidad": 3, "precio_unitario": 10_000, "iva": 0}]
    raiz = _raiz(con, fe.emitir(con, items=items))
    t = raiz.find(f"{NS}DE/{NS}gTotSub")
    v = {h.tag.replace(NS, ""): h.text for h in t}
    assert list(v)[:5] == ["dSubExe", "dSubExo", "dSub5", "dSub10", "dTotOpe"]
    assert v["dSub10"] == "1100000" and v["dSub5"] == "210000" and v["dSubExe"] == "30000"
    assert v["dTotOpe"] == v["dTotGralOpe"] == "1340000"
    assert v["dIVA10"] == "100000" and v["dIVA5"] == "10000" and v["dTotIVA"] == "110000"
    assert v["dBaseGrav10"] == "1000000" and v["dBaseGrav5"] == "200000"
    assert v["dTBasGraIVA"] == "1200000"
    exento = raiz.findall(f"{NS}DE/{NS}gDtipDE/{NS}gCamItem")[2]
    assert _txt(exento, "gCamIVA/iAfecIVA") == "3" and _txt(exento, "gCamIVA/dTasaIVA") == "0"


def test_consumidor_final_innominado(con):
    raiz = _raiz(con, fe.emitir(con, items=[{"descripcion": "x", "precio_unitario": 50_000}]))
    rec = raiz.find(f"{NS}DE/{NS}gDatGralOpe/{NS}gDatRec")
    assert _txt(rec, "iNatRec") == "2" and _txt(rec, "iTipIDRec") == "5"
    assert _txt(rec, "dNumIDRec") == "0" and _txt(rec, "dNomRec") == "Sin Nombre"


def test_contado_y_credito(con):
    contado = _raiz(con, fe.emitir(con, items=[{"descripcion": "x", "precio_unitario": 77_000}]))
    cond = contado.find(f"{NS}DE/{NS}gDtipDE/{NS}gCamCond")
    assert _txt(cond, "iCondOpe") == "1" and _txt(cond, "gPaConEIni/dMonTiPag") == "77000"
    credito = _raiz(con, fe.emitir(con, items=[{"descripcion": "x", "precio_unitario": 77_000}],
                                   plazo_dias=30))
    cond = credito.find(f"{NS}DE/{NS}gDtipDE/{NS}gCamCond")
    assert _txt(cond, "iCondOpe") == "2" and _txt(cond, "gPagCred/dPlazoCre") == "30 días"


def test_nota_de_credito_con_factura_asociada(con):
    fac = fe.emitir(con, items=[{"descripcion": "x", "precio_unitario": 110_000}])
    cdc = con.execute("SELECT cdc FROM documento_electronico WHERE id = ?", (fac,)).fetchone()[0]
    nc = _raiz(con, fe.emitir(con, items=[{"descripcion": "devolución", "precio_unitario": 11_000}],
                              tipo_de="05", cdc_asociado=cdc, motivo="DEVOLUCION"))
    de = nc.find(NS + "DE")
    assert _hijos(de)[-1] == "gCamDEAsoc" and _txt(de, "gCamDEAsoc/dCdCDERef") == cdc
    assert _hijos(de.find(NS + "gDtipDE"))[:1] == ["gCamNCDE"]
    assert _txt(de, "gDtipDE/gCamNCDE/iMotEmi") == "2"
    assert _txt(de, "gDatGralOpe/gOpeCom/iTImp") == "1"
    assert de.find(f"{NS}gDatGralOpe/{NS}gOpeCom/{NS}iTipTra") is None   # solo factura


def test_validacion_para_la_set(con):
    faltan = fe.faltantes_sifen(fe.emisor_config(con))
    assert "Dirección del establecimiento" in faltan and len(faltan) >= 10
    _completar_emisor(con)
    emisor = fe.emisor_config(con)
    fe.validar_para_sifen(emisor, "01")
    with pytest.raises(fe.ErrorFE, match="CDC de la factura"):
        fe.validar_para_sifen(emisor, "05")
    fe.validar_para_sifen(emisor, "04")          # autofactura: ya se puede enviar
    with pytest.raises(fe.ErrorFE, match="todavía no"):
        fe.validar_para_sifen(emisor, "07")      # nota de remisión: todavía no


def test_con_certificado_no_emite_sin_datos_del_emisor(con, monkeypatch):
    monkeypatch.setattr(fe, "cargar_certificado", lambda *a, **k: ("cert", "key"))
    with pytest.raises(fe.ErrorFE, match="faltan datos del emisor"):
        fe.emitir(con, items=[{"descripcion": "x", "precio_unitario": 1000}])


def test_qr_usa_los_valores_del_xml(con):
    _completar_emisor(con)
    de_id = fe.emitir(con, items=[{"descripcion": "x", "cantidad": 3, "precio_unitario": 110_000}],
                      ruc_receptor="80012345-6")
    k = fe.kude(con, de_id)
    assert "dTotGralOpe=330000&dTotIVA=30000&cItems=1" in k["qr"]
    assert "dRucRec=80012345&" in k["qr"]


def test_choque_de_numeracion_dentro_de_otra_transaccion_no_la_deshace(con, monkeypatch):
    """Regresión: con commit=False, un choque de numeración hacía rollback de
    la transacción de quien llamaba y reintentaba: quedaba el DE suelto."""
    _completar_emisor(con)
    fe.emitir(con, items=[{"descripcion": "x", "precio_unitario": 11_000}])
    monkeypatch.setattr(fe, "proximo_numero", lambda *a: "0000001")   # ya usado
    con.execute("INSERT INTO tercero (tipo, nombre) VALUES ('CLIENTE', 'Pendiente')")
    with pytest.raises(fe.ErrorFE, match="Numeración"):
        fe.emitir(con, items=[{"descripcion": "y", "precio_unitario": 11_000}], commit=False)
    import os
    if not os.environ.get("ARANDUKA_TEST_PG"):   # en PG la transacción ya quedó abortada
        assert con.execute("SELECT COUNT(*) FROM tercero WHERE nombre = 'Pendiente'").fetchone()[0] == 1
    con.rollback()   # PostgreSQL exige cerrar la transacción fallida
