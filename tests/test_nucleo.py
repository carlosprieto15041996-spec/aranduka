import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, reportes
from contabilidad.asientos import Linea, ErrorAsiento
from contabilidad.plan_base import PLAN_BASE


def test_asiento_cuadrado_ok(con):
    aid = asientos.registrar(con, "2026-01-02", "Capital", [
        Linea("5720", debe=10000), Linea("1000", haber=10000),
    ])
    assert aid == 1


def test_asiento_descuadrado_falla(con):
    with pytest.raises(ErrorAsiento):
        asientos.registrar(con, "2026-01-02", "malo", [
            Linea("5720", debe=100), Linea("1000", haber=90),
        ])


def test_cuenta_grupo_rechazada(con):
    with pytest.raises(ErrorAsiento):
        asientos.registrar(con, "2026-01-02", "x", [
            Linea("57", debe=100), Linea("1000", haber=100),
        ])


def test_fecha_sin_ejercicio_falla(con):
    with pytest.raises(ErrorAsiento):
        asientos.registrar(con, "2099-01-02", "x", [
            Linea("5720", debe=100), Linea("1000", haber=100),
        ])


def test_balance_comprobacion_cuadra(con):
    asientos.registrar(con, "2026-01-02", "Capital", [
        Linea("5720", debe=10000), Linea("1000", haber=10000)])
    asientos.registrar(con, "2026-01-15", "Venta", [
        Linea("4300", debe=1210), Linea("7000", haber=1000), Linea("4750", haber=210)])
    bc = reportes.balance_comprobacion(con)
    assert bc["cuadra"]
    assert bc["total_saldo_deudor"] == bc["total_saldo_acreedor"]


def test_estado_resultados_y_balance(con):
    asientos.registrar(con, "2026-01-02", "Capital", [
        Linea("5720", debe=10000), Linea("1000", haber=10000)])
    asientos.registrar(con, "2026-01-15", "Venta cobrada", [
        Linea("5720", debe=1000), Linea("7050", haber=1000)])
    asientos.registrar(con, "2026-01-20", "Gasto pagado", [
        Linea("6290", debe=300), Linea("5720", haber=300)])
    er = reportes.estado_resultados(con)
    assert er["total_ingresos"] == 1000
    assert er["total_gastos"] == 300
    assert er["resultado"] == 700
    bg = reportes.balance_general(con)
    assert bg["cuadra"]
    assert bg["total_activo"] == 10700


def test_anulacion_genera_inverso(con):
    aid = asientos.registrar(con, "2026-01-15", "Venta", [
        Linea("4300", debe=1210), Linea("7000", haber=1000), Linea("4750", haber=210)])
    nid = asientos.anular(con, aid)
    assert asientos.obtener(con, aid)["anulado"] == 1
    er = reportes.estado_resultados(con)
    assert er["total_ingresos"] == 0
