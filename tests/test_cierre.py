import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import (conectar, inicializar, cuentas, asientos, cierre,
                          libros_fiscales as lf, reportes, terceros, facturas)
from contabilidad.asientos import Linea
from contabilidad.facturas import Item
from contabilidad.cierre import ErrorCierre
from contabilidad.plan_base import PLAN_BASE


def _operacion_base(con):
    asientos.registrar(con, "2026-01-02", "Capital", [
        Linea("5720", debe=100_000_000), Linea("1000", haber=100_000_000)])
    cli = terceros.crear(con, "CLIENTE", "Cliente A", nif="80012345-6")
    prov = terceros.crear(con, "PROVEEDOR", "Prov B", nif="80098765-4")
    facturas.registrar(con, "VENTA", cli, "V1", "2026-02-10",
                       [Item("Merc", 11_000_000, 1, 0.10)], condicion="CONTADO")
    facturas.registrar(con, "COMPRA", prov, "C1", "2026-03-05",
                       [Item("Insumo", 4_400_000, 1, 0.10)], condicion="CONTADO", cuenta="6000")
    asientos.registrar(con, "2026-03-31", "Alquiler", [
        Linea("6210", debe=3_000_000), Linea("5720", haber=3_000_000)])


def test_regularizar_lleva_resultado_a_1290(con):
    _operacion_base(con)
    cierre.regularizar(con, 2026)
    saldo_1290 = con.execute(
        "SELECT SUM(m.haber - m.debe) FROM movimiento m JOIN asiento a ON a.id=m.asiento_id "
        "WHERE m.cuenta='1290' AND a.anulado=0").fetchone()[0]
    assert round(saldo_1290, 2) == 3_000_000   # 10M ingresos - 7M gastos
    # ingresos y gastos quedan saldados en el año
    er = reportes.estado_resultados(con, "2026-01-01", "2026-12-31")
    assert er["total_ingresos"] == 0 and er["total_gastos"] == 0


def test_no_regularizar_dos_veces(con):
    _operacion_base(con)
    cierre.regularizar(con, 2026)
    with pytest.raises(ErrorCierre):
        cierre.regularizar(con, 2026)


def test_cerrar_traspasa_a_1200_y_marca_cerrado(con):
    _operacion_base(con)
    with pytest.raises(ErrorCierre):
        cierre.cerrar_ejercicio(con, 2026)   # sin regularizar
    cierre.regularizar(con, 2026)
    r = cierre.cerrar_ejercicio(con, 2026)
    assert r["resultado"] == 3_000_000 and r["cerrado"]
    saldo_1200 = con.execute(
        "SELECT SUM(m.haber - m.debe) FROM movimiento m WHERE m.cuenta='1200'").fetchone()[0]
    assert round(saldo_1200, 2) == 3_000_000
    assert con.execute("SELECT cerrado FROM ejercicio WHERE anio=2026").fetchone()[0] == 1
    # no se pueden registrar asientos en ejercicio cerrado
    with pytest.raises(asientos.ErrorAsiento):
        asientos.registrar(con, "2026-06-01", "tarde", [
            Linea("5720", debe=1), Linea("1000", haber=1)])


def test_estado_cierre(con):
    _operacion_base(con)
    st = cierre.estado_cierre(con, 2026)
    assert st["resultado"] == 3_000_000 and not st["regularizado"] and not st["cerrado"]
    cierre.regularizar(con, 2026)
    assert cierre.estado_cierre(con, 2026)["regularizado"]


def test_libro_iva_ventas_y_compras(con):
    _operacion_base(con)
    v = lf.libro_iva_ventas(con)
    assert v["total_gravado"] == 10_000_000 and v["total_iva"] == 1_000_000
    c = lf.libro_iva_compras(con)
    assert c["total_gravado"] == 4_000_000 and c["total_iva"] == 400_000


def test_resumen_iva_formulario_120(con):
    _operacion_base(con)
    r = lf.resumen_iva(con)
    assert r["debito_fiscal"] == 1_000_000 and r["credito_fiscal"] == 400_000
    assert r["saldo"] == 600_000 and r["resultado"] == "A PAGAR"


def test_flujo_caja_cuadra(con):
    _operacion_base(con)
    f = lf.flujo_caja(con, "2026-01-01", "2026-12-31")
    assert f["cuadra"]
    assert f["saldo_inicial"] == 0
    assert f["saldo_final"] == 103_600_000   # 100M + 11M - 4.4M - 3M
    assert round(f["saldo_inicial"] + f["flujo_neto"], 2) == f["saldo_final"]


def test_libro_diario(con):
    _operacion_base(con)
    d = lf.libro_diario(con, "2026-01-01", "2026-12-31")
    assert len(d["asientos"]) == 6   # capital + venta + cobro + compra + pago + alquiler
    assert d["total_debe"] == d["total_haber"]


def test_cerrar_bloquea_si_falta_depreciar_diciembre(con):
    from contabilidad import activos
    _operacion_base(con)
    activos.alta_activo(con, "Notebook", "2026-01-01", 3_600_000, 36,
                        cuenta_activo="2170", contrapartida="1000", generar_asiento=True)
    activos.depreciar_periodo(con, 2026, 1)   # solo enero: falta hasta diciembre
    cierre.regularizar(con, 2026)
    with pytest.raises(ErrorCierre, match="sin depreciar"):
        cierre.cerrar_ejercicio(con, 2026)
    assert cierre.estado_cierre(con, 2026)["prerequisitos_pendientes"]
    # forzar=True lo deja pasar igual, a propósito
    r = cierre.cerrar_ejercicio(con, 2026, forzar=True)
    assert r["cerrado"]


def test_cerrar_no_bloquea_si_la_depreciacion_esta_al_dia(con):
    from contabilidad import activos
    _operacion_base(con)
    activos.alta_activo(con, "Notebook", "2026-01-01", 3_600_000, 12,
                        cuenta_activo="2170", contrapartida="1000", generar_asiento=True)
    for mes in range(1, 13):
        activos.depreciar_periodo(con, 2026, mes)
    cierre.regularizar(con, 2026)
    assert cierre.estado_cierre(con, 2026)["prerequisitos_pendientes"] == []
    r = cierre.cerrar_ejercicio(con, 2026)
    assert r["cerrado"]


def test_reabrir_bloquea_si_el_siguiente_ya_esta_regularizado(con):
    _operacion_base(con)
    cierre.regularizar(con, 2026)
    cierre.cerrar_ejercicio(con, 2026)
    asientos.registrar(con, "2027-01-10", "Venta 2027", [
        Linea("5720", debe=1_000_000), Linea("7000", haber=1_000_000)], abrir_ejercicio=True)
    cierre.regularizar(con, 2027)
    with pytest.raises(ErrorCierre, match="2027"):
        cierre.reabrir_ejercicio(con, 2026)
    cierre.reabrir_ejercicio(con, 2026, forzar=True)   # override explícito, sí funciona
    assert not cierre.estado_cierre(con, 2026)["cerrado"]


def test_ire_y_estado_cierre_no_dan_cero_despues_de_regularizar(con):
    """Regresión: tras `regularizar`, ingresos y gastos quedan saldados y el IRE,
    el IRP y el estado del cierre leían 0. Tienen que ver la actividad del año."""
    from contabilidad import liquidaciones as L
    _operacion_base(con)
    ire_antes = L.liquidacion_ire(con, 2026)
    irp_antes = L.liquidacion_irp_contribuyente(con, 2026)
    cierre.regularizar(con, 2026)
    ire = L.liquidacion_ire(con, 2026)
    assert ire["impuesto_liquidado"] == ire_antes["impuesto_liquidado"] > 0
    assert L.liquidacion_irp_contribuyente(con, 2026)["ingresos"] == irp_antes["ingresos"]
    est = cierre.estado_cierre(con, 2026)
    assert est["regularizado"] and est["resultado"] == 3_000_000
    er = reportes.estado_resultados(con, "2026-01-01", "2026-12-31", sin_regularizacion=True)
    assert er["total_ingresos"] == 10_000_000
    # el balance sigue cuadrando y no cuenta el resultado dos veces
    bg = reportes.balance_general(con, "2026-12-31")
    assert bg["cuadra"] and bg["resultado_ejercicio"] == 0


def test_ejercicio_cerrado_no_se_modifica(con):
    """Regresión: con 2026 cerrado se podía eliminar, reimputar o anular (con
    fecha de 2027) una factura de 2026, y los saldos del año cerrado cambiaban."""
    from contabilidad.facturas import ErrorFactura
    cli = terceros.crear(con, "CLIENTE", "Cliente A", nif="80012345-6")
    f1 = facturas.registrar(con, "VENTA", cli, "V1", "2026-02-10",
                            [Item("Merc", 11_000_000, 1, 0.10)], condicion="CREDITO")
    f2 = facturas.registrar(con, "VENTA", cli, "V2", "2026-02-11",
                            [Item("Merc", 2_200_000, 1, 0.10)], condicion="CREDITO")
    cierre.regularizar(con, 2026)
    cierre.cerrar_ejercicio(con, 2026, forzar=True)
    antes = reportes.balance_comprobacion(con, None, "2026-12-31")["filas"]
    for intento in (lambda: facturas.reimputar(con, f1, "7050"),
                    lambda: facturas.eliminar(con, f2),
                    lambda: facturas.anular(con, f1, fecha="2027-01-15")):
        with pytest.raises(ErrorFactura, match="cerrado"):
            intento()
    aid = con.execute("SELECT asiento_id FROM factura WHERE id = ?", (f1,)).fetchone()[0]
    with pytest.raises(asientos.ErrorAsiento, match="cerrado"):
        asientos.anular(con, aid, fecha="2027-01-15")
    assert reportes.balance_comprobacion(con, None, "2026-12-31")["filas"] == antes


def test_iva_confirmado_no_se_modifica_hasta_reabrir(con):
    from contabilidad import marangatu
    from contabilidad.facturas import ErrorFactura
    cli = terceros.crear(con, "CLIENTE", "Cliente A", nif="80012345-6")
    f1 = facturas.registrar(con, "VENTA", cli, "V1", "2026-02-10",
                            [Item("Merc", 11_000_000, 1, 0.10)], condicion="CREDITO")
    marangatu.confirmar_declaracion(con, "2026-02")
    with pytest.raises(ErrorFactura, match="confirmado"):
        facturas.anular(con, f1)
    with pytest.raises(ErrorFactura, match="confirmado"):
        facturas.registrar(con, "VENTA", cli, "V2", "2026-02-20",
                           [Item("Merc", 1_100_000, 1, 0.10)], condicion="CREDITO")
    facturas.reimputar(con, f1, "7050")      # cambiar la cuenta no toca el IVA: se permite
    marangatu.reabrir_periodo(con, "2026-02")
    facturas.anular(con, f1)                 # reabierto: ahora sí
