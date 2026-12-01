"""Reporte "Consulta de Comprobantes Electrónicos" de Marangatú: lectura y
conciliación contra lo registrado. Las filas son las de la muestra que pasó el
contador (dic-2026)."""
import pytest

from contabilidad import config, facturas, terceros
from contabilidad import marangatu_consulta as mc
from contabilidad.facturas import Item

ENC = ("﻿TIPO_COMPROBANTE;CODIGO_TIPO_COMPROBANTE;TIMBRADO;NUMERO_COMPROBANTE;FECHA_EMISION;"
       "RUC_EMISOR;DV_EMISOR;RAZON_SOCIAL_EMISOR;RUC_RECEPTOR;DV_RECEPTOR;RAZON_SOCIAL_RECEPTOR;"
       "CONDICION_VENTA;MONEDA;TIPO_CAMBIO;GRAVADA_10;IVA_10;GRAVADA_5;IVA_5;EXENTA;"
       "TOTAL_COMPROBANTE;CDC;ESTADO_SIFEN")
VENTA = ("Factura Electrónica;101;16543210;001-001-0001450;01/12/2026;80012345;6;EMPRESA EJEMPLO S.A.;"
         "4567890;1;CLIENTE S.R.L.;Contado;PYG;1;10000000;1000000;0;0;0;11000000;"
         "01800123456001001000145022026120119876543218;Aprobado")
COMPRA = ("Factura Electrónica;101;16987654;001-001-0000089;02/12/2026;3456789;2;JUAN PEREZ CONSULTOR;"
          "80012345;6;EMPRESA EJEMPLO S.A.;Contado;PYG;1;2000000;200000;0;0;0;2200000;"
          "01034567892001001000008912026120211234567890;Aprobado")
NC = ("Nota de Crédito Electrónica;110;16543210;001-001-0000012;03/12/2026;80012345;6;"
      "EMPRESA EJEMPLO S.A.;4567890;1;CLIENTE S.R.L.;Crédito;PYG;1;1000000;100000;0;0;0;1100000;"
      "05800123456001001000001222026120315554443332;Aprobado")
CSV = "\r\n".join([ENC, VENTA, COMPRA, NC]) + "\r\n"


@pytest.fixture
def empresa(con):
    config.set(con, "fe_ruc", "80012345")
    config.set(con, "fe_dv", "6")
    return con


def test_lee_la_muestra_de_marangatu():
    r = mc.leer_csv(CSV)
    assert r["errores"] == []
    v, c, nc = r["filas"]
    assert v["fecha"] == "2026-12-01" and v["gravado_10"] == 10_000_000 and v["iva_10"] == 1_000_000
    assert v["total"] == 11_000_000 and v["clase"] == "FAC" and v["aprobado"]
    assert c["ruc_emisor"] == "3456789" and c["nombre_emisor"] == "JUAN PEREZ CONSULTOR"
    assert nc["clase"] == "NC" and nc["condicion"] == "CREDITO"


def test_columnas_por_nombre_montos_con_puntos_y_total_inconsistente():
    texto = ("ESTADO_SIFEN;TOTAL_COMPROBANTE;GRAVADA_10;IVA_10;NUMERO_COMPROBANTE;FECHA_EMISION;"
             "RUC_EMISOR;RUC_RECEPTOR\n"
             "Aprobado;1.100.000;1.000.000;100.000;001-001-0000001;05/12/2026;1;2\n"
             "Aprobado;999;1.000.000;100.000;001-001-0000002;05/12/2026;1;2\n"
             "Aprobado;1;0;0;001-001-0000003;31/02/2026;1;2\n")
    r = mc.leer_csv(texto)
    assert r["filas"][0]["total"] == 1_100_000
    assert len(r["filas"]) == 2
    probs = " ".join(e["problema"] for e in r["errores"])
    assert "no da el total" in probs and "ilegible" in probs


def test_rechaza_un_csv_que_no_es_el_reporte():
    with pytest.raises(mc.ErrorConsulta, match="faltan las columnas"):
        mc.leer_csv("FECHA;IMPORTE\n01/12/2026;100\n")


def test_conciliar_separa_coinciden_faltantes_y_diferencias(empresa):
    con = empresa
    cli = terceros.crear(con, "CLIENTE", "Cliente SRL", nif="4567890-1")
    facturas.registrar(con, "VENTA", cli, "001-001-0001450", "2026-12-01",
                       [Item("Servicio", 11_000_000)], timbrado="16543210")
    r = mc.conciliar(con, CSV)
    assert r["resumen"]["coinciden"] == 1
    assert [x["numero"] for x in r["faltan_en_aranduka"]] == ["001-001-0000089", "001-001-0000012"]
    assert {x["lado"] for x in r["faltan_en_aranduka"]} == {"COMPRA", "VENTA"}
    assert r["resumen"]["compras_sin_cargar"] == 1

    # importe distinto -> diferencia
    con.execute("UPDATE factura SET total = 10000000 WHERE numero = '001-001-0001450'")
    r = mc.conciliar(con, CSV)
    assert r["resumen"]["diferencias"] == 1 and "total" in r["diferencias"][0]["problema"]


def test_cancelado_en_sifen_pero_registrado_en_aranduka(empresa):
    con = empresa
    cli = terceros.crear(con, "CLIENTE", "Cliente SRL", nif="4567890-1")
    facturas.registrar(con, "VENTA", cli, "001-001-0001450", "2026-12-01",
                       [Item("Servicio", 11_000_000)], timbrado="16543210")
    r = mc.conciliar(con, ENC + "\n" + VENTA.replace(";Aprobado", ";Cancelado") + "\n")
    assert r["no_aprobados"] == 1
    assert len(r["no_aprobados_registrados"]) == 1 and r["coinciden"] == []


def test_sin_ruc_de_empresa_no_concilia(con):
    config.set(con, "fe_ruc", "")
    with pytest.raises(mc.ErrorConsulta, match="RUC"):
        mc.conciliar(con, CSV)


def test_csv_de_otra_empresa_queda_como_ajeno(empresa):
    config.set(empresa, "fe_ruc", "80099999")
    r = mc.conciliar(empresa, CSV)
    assert len(r["ajenos"]) == 3 and r["faltan_en_aranduka"] == []


def test_registrar_compras_faltantes(empresa):
    con = empresa
    cdc = "01034567892001001000008912026120211234567890"
    r = mc.registrar_compras(con, CSV, [cdc, "05800123456001001000001222026120315554443332"])
    assert len(r["creadas"]) == 1
    assert "no es una compra" in r["saltadas"][0]["motivo"]   # la NC es una venta
    f = con.execute("SELECT f.*, t.nif, t.nombre FROM factura f JOIN tercero t ON t.id = f.tercero_id "
                    "WHERE f.id = ?", (r["creadas"][0]["factura_id"],)).fetchone()
    assert f["tipo"] == "COMPRA" and f["total"] == 2_200_000 and f["iva_10"] == 200_000
    assert f["timbrado"] == "16987654" and f["nif"] == "3456789-2" and f["fecha"] == "2026-12-02"
    # ya registrada: la segunda vez no duplica y la conciliación la da por buena
    r2 = mc.registrar_compras(con, CSV, [cdc])
    assert r2["creadas"] == [] and "ya está registrada" in r2["saltadas"][0]["motivo"]
    assert mc.conciliar(con, CSV)["resumen"]["compras_sin_cargar"] == 0


def test_registrar_compras_es_todo_o_nada(empresa, monkeypatch):
    con = empresa
    original = facturas.registrar

    def falla(*a, **k):
        original(*a, **k)
        raise facturas.ErrorFactura("boom")
    monkeypatch.setattr(facturas, "registrar", falla)
    with pytest.raises(facturas.ErrorFactura):
        mc.registrar_compras(con, CSV, ["01034567892001001000008912026120211234567890"])
    assert con.execute("SELECT COUNT(*) AS n FROM factura").fetchone()["n"] == 0
    assert con.execute("SELECT COUNT(*) AS n FROM tercero WHERE nif = '3456789-2'").fetchone()["n"] == 0


# ---------------------------------------------------------------- por la API
@pytest.fixture
def api(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import empresas, seguridad
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    slug = empresas.crear(control, "Empresa Ejemplo")["slug"]
    control.commit()
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        tok = cli.post("/auth/login", json={"usuario": "admin",
                                            "clave": "clave-larga-123"}).json()["token"]
        cli.hdr = {"Authorization": f"Bearer {tok}", "X-Empresa": slug}
        yield cli


def test_api_concilia_y_registra(api):
    assert api.put("/parametros/fe_ruc", headers=api.hdr,
                   params={"valor": "80012345"}).status_code == 200
    r = api.post("/marangatu-consulta/conciliar", headers=api.hdr, json={"csv": "x;y\n1;2"})
    assert r.status_code == 400 and "faltan las columnas" in r.json()["detail"]
    r = api.post("/marangatu-consulta/conciliar", headers=api.hdr, json={"csv": CSV})
    assert r.status_code == 200, r.text
    assert r.json()["resumen"]["compras_sin_cargar"] == 1
    r = api.post("/marangatu-consulta/compras", headers=api.hdr,
                 json={"csv": CSV, "claves": ["01034567892001001000008912026120211234567890"]})
    assert r.status_code == 201, r.text
    assert len(r.json()["creadas"]) == 1
