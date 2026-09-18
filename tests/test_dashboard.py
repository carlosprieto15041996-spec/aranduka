import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, terceros, cartera, dashboard
from contabilidad.asientos import Linea
from contabilidad.plan_base import PLAN_BASE


def test_resumen_vacio(con):
    r = dashboard.resumen(con)
    assert r["moneda"] == "PYG"
    assert r["tesoreria"] == 0 and r["resultado"] == 0
    assert r["por_cobrar"]["total"] == 0
    assert r["ventas_mensuales"] == []


def test_resumen_con_datos(con):
    asientos.registrar(con, "2026-01-02", "Capital", [
        Linea("5720", debe=100_000_000), Linea("1000", haber=100_000_000)])
    asientos.registrar(con, "2026-01-15", "Venta contado", [
        Linea("5720", debe=11_000_000), Linea("7000", haber=10_000_000), Linea("4750", haber=1_000_000)])
    asientos.registrar(con, "2026-02-10", "Gasto alquiler", [
        Linea("6210", debe=3_000_000), Linea("5720", haber=3_000_000)])
    cli = terceros.crear(con, "CLIENTE", "Cliente A", dias_pago=30)
    cartera.registrar_documento(con, cli, "F1", "2026-01-20", 5_000_000, generar_asiento=False,
                                vencimiento="2026-02-20")

    r = dashboard.resumen(con, hasta="2026-03-01")
    assert r["tesoreria"] == 108_000_000
    assert r["ingresos"] == 10_000_000
    assert r["gastos"] == 3_000_000
    assert r["resultado"] == 7_000_000
    assert r["por_cobrar"]["total"] == 5_000_000
    assert r["por_cobrar"]["vencido"] == 5_000_000     # venció el 2026-02-20
    meses = {m["mes"]: m["importe"] for m in r["ventas_mensuales"]}
    assert meses["2026-01"] == 10_000_000
    assert r["gastos_por_cuenta"][0]["cuenta"] == "6210"
    assert len(r["tesoreria_detalle"]) == 2   # 5700 y 5720


def test_ratios_financieros(con):
    asientos.registrar(con, "2026-01-02", "Capital", [
        Linea("5720", debe=10_000_000), Linea("1000", haber=10_000_000)])
    asientos.registrar(con, "2026-01-10", "Compra a crédito", [
        Linea("6000", debe=4_000_000), Linea("4000", haber=4_000_000)])
    r = dashboard.resumen(con, hasta="2026-03-01")
    # activo corriente 10M (caja), pasivo corriente 4M (proveedores)
    assert r["ratios"]["liquidez_corriente"] == 2.5
    assert r["ratios"]["endeudamiento"] == round(4_000_000 / 10_000_000, 2)


def test_comparacion_anual(con):
    asientos.registrar(con, "2025-06-01", "Venta año pasado", [
        Linea("5720", debe=5_000_000), Linea("7000", haber=5_000_000)])
    asientos.registrar(con, "2026-06-01", "Venta este año", [
        Linea("5720", debe=8_000_000), Linea("7000", haber=8_000_000)])
    r = dashboard.resumen(con, hasta="2026-12-31")
    comp = r["comparacion_anual"]
    assert comp["ventas_actual"] == 8_000_000
    assert comp["ventas_anterior"] == 5_000_000
    assert comp["variacion_ventas_pct"] == 60.0
