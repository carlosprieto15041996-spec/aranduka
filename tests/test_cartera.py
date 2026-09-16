import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, terceros, cartera
from contabilidad.cartera import ErrorCartera
from contabilidad.plan_base import PLAN_BASE


def test_crear_tercero_cuenta_control_por_defecto(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    assert terceros.obtener(con, cid)["cuenta"] == "4300"
    pid = terceros.crear(con, "PROVEEDOR", "Prov B")
    assert terceros.obtener(con, pid)["cuenta"] == "4000"


def test_documento_vencimiento_por_dias_pago(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A", dias_pago=45)
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-01", 100.0)
    d = con.execute("SELECT * FROM documento WHERE id = ?", (did,)).fetchone()
    assert d["sentido"] == "COBRAR"
    assert d["vencimiento"] == "2026-02-15"


def test_aplicacion_parcial_y_total(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-01", 1000.0)
    cartera.aplicar(con, did, 400.0, "2026-01-10")
    assert con.execute("SELECT estado FROM documento WHERE id=?", (did,)).fetchone()[0] == "PARCIAL"
    assert terceros.saldo(con, cid) == 600.0
    cartera.aplicar(con, did, 600.0, "2026-01-20")
    assert con.execute("SELECT estado FROM documento WHERE id=?", (did,)).fetchone()[0] == "SALDADO"
    assert terceros.saldo(con, cid) == 0.0


def test_sobrepago_rechazado(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-01", 100.0)
    with pytest.raises(ErrorCartera):
        cartera.aplicar(con, did, 150.0, "2026-01-10")


def test_numero_duplicado_rechazado(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    cartera.registrar_documento(con, cid, "F1", "2026-01-01", 100.0)
    with pytest.raises(ErrorCartera):
        cartera.registrar_documento(con, cid, "F1", "2026-02-01", 200.0)


def test_numero_duplicado_no_deja_asiento_huerfano(con):
    # antes, _asiento_factura() comiteaba el asiento de una (ignoraba el
    # commit=False implícito de la transacción); si el INSERT INTO documento
    # fallaba después (numero duplicado), el asiento ya generado quedaba
    # comiteado y huérfano en el mayor
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    cartera.registrar_documento(con, cid, "F1", "2026-01-01", 1210.0, iva=210.0)
    antes = con.execute("SELECT COUNT(*) FROM asiento").fetchone()[0]
    with pytest.raises(ErrorCartera):
        cartera.registrar_documento(con, cid, "F1", "2026-02-01", 2420.0, iva=420.0)
    despues = con.execute("SELECT COUNT(*) FROM asiento").fetchone()[0]
    assert despues == antes


def test_aplicar_con_retencion_sin_asiento_falla(con):
    # una retención sin generar_asiento ni asiento_id propio quedaba con
    # asiento_id=NULL: el Formulario 120/libro de retenciones la contaba
    # pero el mayor contable nunca reflejaba el pasivo/crédito
    pid = terceros.crear(con, "PROVEEDOR", "Prov B")
    did = cartera.registrar_documento(con, pid, "C1", "2026-01-10", 1_000_000.0)
    with pytest.raises(ErrorCartera):
        cartera.aplicar(con, did, 1_000_000.0, "2026-01-20", generar_asiento=False,
                        retencion_iva=100_000.0)


def test_no_anular_con_aplicaciones(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-01", 100.0)
    cartera.aplicar(con, did, 50.0, "2026-01-10")
    with pytest.raises(ErrorCartera):
        cartera.anular_documento(con, did)


def test_anular_aplicacion_revierte_y_deja_pendiente(con):
    from contabilidad import reportes
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-01", 1000.0)
    apid = cartera.aplicar(con, did, 1000.0, "2026-01-10", medio="banco")
    asiento_id = con.execute("SELECT asiento_id FROM aplicacion WHERE id=?", (apid,)).fetchone()[0]

    cartera.anular_aplicacion(con, apid, "2026-01-15")

    assert con.execute("SELECT estado FROM documento WHERE id=?", (did,)).fetchone()[0] == "PENDIENTE"
    assert terceros.saldo(con, cid) == 1000.0                       # vuelve a deber todo
    assert con.execute("SELECT COUNT(*) FROM aplicacion WHERE id=?", (apid,)).fetchone()[0] == 0
    assert con.execute("SELECT anulado FROM asiento WHERE id=?", (asiento_id,)).fetchone()[0] == 1
    assert reportes.balance_comprobacion(con)["cuadra"]
    # y ahora sí se puede anular el documento entero
    cartera.anular_documento(con, did)


def test_anular_una_de_dos_aplicaciones(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-01", 1000.0)
    a1 = cartera.aplicar(con, did, 400.0, "2026-01-10")
    a2 = cartera.aplicar(con, did, 600.0, "2026-01-20")
    assert con.execute("SELECT estado FROM documento WHERE id=?", (did,)).fetchone()[0] == "SALDADO"

    cartera.anular_aplicacion(con, a2)

    assert con.execute("SELECT estado FROM documento WHERE id=?", (did,)).fetchone()[0] == "PARCIAL"
    assert terceros.saldo(con, cid) == 600.0
    assert con.execute("SELECT COUNT(*) FROM aplicacion WHERE id=?", (a1,)).fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM aplicacion WHERE id=?", (a2,)).fetchone()[0] == 0


def test_anular_aplicacion_con_retencion(con):
    from contabilidad import retenciones
    pid = terceros.crear(con, "PROVEEDOR", "Prov B")
    did = cartera.registrar_documento(con, pid, "C1", "2026-01-10", 1_000_000.0)
    apid = cartera.aplicar(con, did, 1_000_000.0, "2026-01-20", medio="banco",
                           retencion_iva=100_000.0, ret_numero="R-1")
    rid = retenciones.listar(con)[0]["id"]

    cartera.anular_aplicacion(con, apid)

    assert con.execute("SELECT estado FROM retencion WHERE id=?", (rid,)).fetchone()[0] == "ANULADA"
    assert con.execute("SELECT estado FROM documento WHERE id=?", (did,)).fetchone()[0] == "PENDIENTE"


def test_detalle_lista_aplicaciones(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-01", 1000.0)
    cartera.aplicar(con, did, 300.0, "2026-01-10")
    d = cartera.detalle(con, did)
    assert d["numero"] == "F1" and d["tercero"] == "Cliente A"
    assert d["aplicado"] == 300.0 and d["pendiente"] == 700.0
    assert len(d["aplicaciones"]) == 1 and d["aplicaciones"][0]["importe"] == 300.0
    with pytest.raises(ErrorCartera):
        cartera.anular_aplicacion(con, 999_999)


def test_factura_venta_genera_asiento(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-15", 1210.0, iva=210.0)
    d = con.execute("SELECT * FROM documento WHERE id=?", (did,)).fetchone()
    assert d["asiento_id"] is not None and d["asiento_auto"] == 1
    a = asientos.obtener(con, d["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["4300"] == (1210.0, 0.0)
    assert movs["7000"] == (0.0, 1000.0)
    assert movs["4750"] == (0.0, 210.0)


def test_factura_compra_genera_asiento(con):
    pid = terceros.crear(con, "PROVEEDOR", "Prov B")
    did = cartera.registrar_documento(con, pid, "C1", "2026-01-10", 2420.0, iva=420.0)
    d = con.execute("SELECT * FROM documento WHERE id=?", (did,)).fetchone()
    a = asientos.obtener(con, d["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["6000"] == (2000.0, 0.0)
    assert movs["4700"] == (420.0, 0.0)
    assert movs["4000"] == (0.0, 2420.0)


def test_cobro_genera_asiento_segun_medio(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-15", 500.0)
    apid = cartera.aplicar(con, did, 500.0, "2026-01-20", medio="caja")
    ap = con.execute("SELECT * FROM aplicacion WHERE id=?", (apid,)).fetchone()
    a = asientos.obtener(con, ap["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["5700"] == (500.0, 0.0)   # caja
    assert movs["4300"] == (0.0, 500.0)


def test_base_mas_iva_incoherente_falla(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    with pytest.raises(ErrorCartera):
        cartera.registrar_documento(con, cid, "F1", "2026-01-15", 1000.0, base=900.0, iva=200.0)


def test_anular_documento_revierte_asiento(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-15", 1210.0, iva=210.0)
    d = con.execute("SELECT asiento_id FROM documento WHERE id=?", (did,)).fetchone()
    cartera.anular_documento(con, did)
    assert con.execute("SELECT estado FROM documento WHERE id=?", (did,)).fetchone()[0] == "ANULADO"
    assert asientos.obtener(con, d["asiento_id"])["anulado"] == 1
    from contabilidad import reportes
    assert reportes.estado_resultados(con)["total_ingresos"] == 0


def test_sin_asiento_si_generar_asiento_false(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A")
    did = cartera.registrar_documento(con, cid, "F1", "2026-01-15", 100.0, generar_asiento=False)
    assert con.execute("SELECT asiento_id FROM documento WHERE id=?", (did,)).fetchone()[0] is None


def test_vencidos_y_aging(con):
    cid = terceros.crear(con, "CLIENTE", "Cliente A", dias_pago=30)
    cartera.registrar_documento(con, cid, "F1", "2026-01-01", 100.0)   # vence 2026-01-31
    cartera.registrar_documento(con, cid, "F2", "2026-01-01", 200.0, vencimiento="2026-12-31")
    venc = cartera.vencidos(con, "COBRAR", a_fecha="2026-03-15")
    assert {v["numero"] for v in venc} == {"F1"}
    ag = cartera.aging(con, "COBRAR", a_fecha="2026-03-15")
    fila = ag["filas"][0]
    assert fila["+90"] == 0.0
    assert fila["31-60"] == 100.0        # 43 días vencido
    assert fila["Al corriente"] == 200.0
    assert ag["totales"]["total"] == 300.0
