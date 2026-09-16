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


def test_asiento_no_queda_descuadrado_por_redondeo_de_linea(con):
    # dos líneas de 1.005 al debe (redondean a 1.0 cada una = 2.0) vs una
    # línea de 2.01 al haber: la SUMA cruda cuadra (2.01 == 2.01) pero el
    # valor que de verdad se graba por línea, redondeado, no — antes esto
    # pasaba la validación y dejaba un asiento descuadrado en la base
    with pytest.raises(ErrorAsiento):
        asientos.registrar(con, "2026-01-02", "redondeo", [
            Linea("5720", debe=1.005), Linea("5720", debe=1.005), Linea("1000", haber=2.01),
        ])


def test_importe_negativo_rechazado(con):
    # dos importes negativos "cuadran" matemáticamente (-100 == -100) y
    # pasaban todas las validaciones en Python, reventando recién en el
    # INSERT con una excepción cruda de la base (500 no controlado en la API)
    with pytest.raises(ErrorAsiento):
        asientos.registrar(con, "2026-01-02", "negativo", [
            Linea("5720", debe=-100), Linea("1000", haber=-100),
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


def test_abrir_ejercicio_respeta_commit_false(con):
    # antes, abrir_ejercicio=True hacía commit() de una SIN IMPORTAR el
    # commit=False del caller — confirmaba de paso todo lo que ya estuviera
    # pendiente en la conexión, rompiendo la atomicidad de facturas/notas en
    # la primera del año (el propio caso de uso real de este flag)
    assert con.execute("SELECT 1 FROM ejercicio WHERE anio = 2031").fetchone() is None
    asientos.registrar(con, "2031-03-10", "primer asiento del año", [
        Linea("5720", debe=1000), Linea("1000", haber=1000)],
        abrir_ejercicio=True, commit=False)
    con.rollback()
    assert con.execute("SELECT 1 FROM ejercicio WHERE anio = 2031").fetchone() is None


def test_anulacion_genera_inverso(con):
    aid = asientos.registrar(con, "2026-01-15", "Venta", [
        Linea("4300", debe=1210), Linea("7000", haber=1000), Linea("4750", haber=210)])
    nid = asientos.anular(con, aid)
    assert asientos.obtener(con, aid)["anulado"] == 1
    er = reportes.estado_resultados(con)
    assert er["total_ingresos"] == 0
