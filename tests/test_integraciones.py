import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import (conectar, inicializar, cuentas, asientos, inventario,
                          ruc, facturacion_electronica as fe, integraciones as integ)
from contabilidad.plan_base import PLAN_BASE


# ---------------- RUC ----------------
def test_ruc_dv_round_trip():
    for base in ("80017578", "1234567", "800012345", "4179263"):
        formateado = ruc.con_dv(base)
        assert ruc.es_valido(formateado)


def test_ruc_dv_incorrecto():
    base = "80017578"
    bueno = ruc.con_dv(base)
    malo = base + "-" + str((int(bueno[-1]) + 1) % 10)
    assert not ruc.es_valido(malo)


def test_ruc_dv_deterministico():
    assert ruc.digito_verificador("80017578") == ruc.digito_verificador("80017578")
    assert 0 <= ruc.digito_verificador("80017578") <= 9


# ---------------- Facturación electrónica ----------------
def test_cdc_44_digitos_y_dv(con):
    de_id = fe.emitir(con, items=[{"descripcion": "Servicio", "cantidad": 1,
                                   "precio_unitario": 1_100_000, "iva": 0.10}],
                      ruc_receptor="80012345-6", nombre_receptor="Cliente SA",
                      codigo_seguridad="123456789")
    d = con.execute("SELECT * FROM documento_electronico WHERE id=?", (de_id,)).fetchone()
    assert len(d["cdc"]) == 44 and d["cdc"].isdigit()
    assert fe.validar_cdc(d["cdc"])
    assert d["estado"] == "GENERADO"
    assert "<rDE" in d["xml"] and d["cdc"] in d["xml"]


def test_numeracion_incremental(con):
    a = fe.emitir(con, items=[{"descripcion": "x", "precio_unitario": 100000}])
    b = fe.emitir(con, items=[{"descripcion": "y", "precio_unitario": 100000}])
    na = con.execute("SELECT numero FROM documento_electronico WHERE id=?", (a,)).fetchone()[0]
    nb = con.execute("SELECT numero FROM documento_electronico WHERE id=?", (b,)).fetchone()[0]
    assert int(nb) == int(na) + 1


def test_transmitir_simulado_aprueba(con):
    de_id = fe.emitir(con, items=[{"descripcion": "x", "precio_unitario": 500000}])
    r = fe.transmitir(con, de_id)
    assert r["estado"] == "APROBADO"
    assert con.execute("SELECT estado FROM documento_electronico WHERE id=?",
                       (de_id,)).fetchone()[0] == "APROBADO"
    k = fe.kude(con, de_id)
    assert k["cdc"] and k["numero"].startswith("001-001-")


def test_qr_y_kude(con):
    from contabilidad import config
    config.set(con, "fe_csc", "ABCD1234EFGH5678")
    de_id = fe.emitir(con, items=[{"descripcion": "Heladera", "cantidad": 2,
                                   "precio_unitario": 3_300_000, "iva": 0.10}],
                      ruc_receptor="80012345-6", nombre_receptor="Cliente SA")
    k = fe.kude(con, de_id)
    assert k["qr"].startswith("https://ekuatia.set.gov.py/consultas-test/qr?")  # ambiente test
    assert "cHashQR=" in k["qr"] and "IdCSC=0001" in k["qr"]
    assert k["csc_configurado"] is True and k["qr_firmado"] is False
    html_ = fe.kude_html(con, de_id)
    # el KuDE imprime el CDC en grupos de 4 dígitos (Guía técnica SIFEN, 2.3)
    cdc_grupos = " ".join(k["cdc"][i:i + 4] for i in range(0, 44, 4))
    assert "<svg" in html_ and cdc_grupos in html_ and "Heladera" in html_


def test_eventos_xml():
    x = fe.evento_cancelacion("0" * 44, "error de carga")
    assert "<rGeVeCan>" in x and "error de carga" in x
    y = fe.evento_inutilizacion("12345678", "1", "1", 5, 9, "01", "salto")
    assert "<dNumIn>0000005</dNumIn>" in y and "<dNumFin>0000009</dNumFin>" in y


def test_transmisor_sifen_sin_certificado(con):
    de = con.execute("SELECT * FROM documento_electronico LIMIT 1").fetchone()
    with pytest.raises(fe.ErrorFE):
        fe.TransmisorSIFEN("test").enviar(de)


def test_emitir_desde_documento_cartera(con):
    from contabilidad import terceros, cartera
    cli = terceros.crear(con, "CLIENTE", "Aurora SA", nif="80012345-6")
    doc = cartera.registrar_documento(con, cli, "F1", "2026-01-15", 1_100_000, iva=100_000)
    de_id = fe.emitir_desde_documento(con, doc)
    d = con.execute("SELECT * FROM documento_electronico WHERE id=?", (de_id,)).fetchone()
    assert d["cartera_documento_id"] == doc
    assert d["nombre_receptor"] == "Aurora SA"


# ---------------- Integraciones ----------------
def test_autenticacion(con):
    r = integ.crear_integracion(con, "tienda", "ECOMMERCE", "Mi Tienda")
    assert integ.autenticar(con, "tienda", r["api_key"])["slug"] == "tienda"
    with pytest.raises(integ.ErrorIntegracion):
        integ.autenticar(con, "tienda", "clave-mala")


def test_evento_idempotente(con):
    integ.crear_integracion(con, "tpv", "TPV", "Caja 1")
    a = integ.registrar_evento(con, "tpv", "ticket-1", "venta", {"items": []})
    b = integ.registrar_evento(con, "tpv", "ticket-1", "venta", {"items": []})
    assert a["duplicado"] is False and b["duplicado"] is True and a["id"] == b["id"]


def test_procesar_venta_ecommerce_completa(con):
    integ.crear_integracion(con, "shop", "ECOMMERCE", "Shop", config_json={"emitir_de": True})
    pid = inventario.crear_producto(con, "CAM-AZ", "Camiseta", "PROMEDIO")
    inventario.entrada(con, pid, "2026-01-01", 100, 40_000, contrapartida="4000")

    integ.registrar_evento(con, "shop", "ORD-1001", "venta", {
        "fecha": "2026-02-01",
        "cliente": {"nombre": "Juan Web", "ruc": "80012345-6"},
        "items": [{"sku": "CAM-AZ", "cantidad": 3, "precio_unitario": 90_000, "iva": 0.10}],
        "pagado": True, "medio_pago": "tarjeta",
    })
    r = integ.procesar_pendientes(con, "shop")
    assert not r["errores"] and len(r["procesados"]) == 1
    res = r["procesados"][0]
    assert res["total"] == 270_000
    assert res["salidas_inventario"][0]["sku"] == "CAM-AZ"
    assert "cobro_id" in res
    assert res["documento_electronico"]["estado"] == "APROBADO"

    # stock rebajado
    assert inventario.obtener(con, pid)["stock_cantidad"] == 97
    # cliente creado, documento cobrado
    d = con.execute("SELECT estado FROM documento WHERE numero LIKE 'SHOP-%'").fetchone()
    assert d["estado"] == "SALDADO"
    # reproceso no duplica
    r2 = integ.procesar_pendientes(con, "shop")
    assert r2["procesados"] == [] and r2["errores"] == []


def test_procesar_evento_con_error_queda_marcado(con):
    integ.crear_integracion(con, "shop", "ECOMMERCE", "Shop")
    integ.registrar_evento(con, "shop", "ORD-BAD", "venta", {"items": []})
    r = integ.procesar_pendientes(con, "shop")
    assert len(r["errores"]) == 1
    assert con.execute("SELECT estado FROM evento_integracion WHERE external_id='ORD-BAD'"
                       ).fetchone()[0] == "ERROR"
