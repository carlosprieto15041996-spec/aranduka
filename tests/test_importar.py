import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, terceros, importar, reportes
from contabilidad.importar import ErrorImportacion
from contabilidad.plan_base import PLAN_BASE


# ---------------- lectura ----------------
def test_leer_csv_detecta_separador():
    filas = importar.leer_csv("tipo;nombre;ruc\nCLIENTE;Aurora SA;80012345-6\n")
    assert filas == [{"tipo": "CLIENTE", "nombre": "Aurora SA", "ruc": "80012345-6"}]
    filas2 = importar.leer_csv("a,b\n1,2\n")
    assert filas2 == [{"a": "1", "b": "2"}]


# ---------------- plan de cuentas ----------------
def test_importar_plan_cuentas(con):
    r = importar.importar_plan_cuentas(con, [
        {"codigo": "6285", "nombre": "Publicidad", "naturaleza": "GASTO", "codigo_padre": "62"},
        {"codigo": "1010", "nombre": "Caja chica", "naturaleza": "ACTIVO", "codigo_padre": "57"},
        {"codigo": "9999", "nombre": "Malo", "naturaleza": "INVENTADA", "codigo_padre": ""},
    ])
    assert r["importados"] == 2 and len(r["errores"]) == 1
    assert cuentas.obtener(con, "6285")["nombre"] == "Publicidad"


# ---------------- terceros ----------------
def test_importar_terceros_idempotente(con):
    filas = [{"tipo": "CLIENTE", "nombre": "Aurora SA", "ruc": "80012345-6", "dias_pago": "30"},
             {"tipo": "PROVEEDOR", "nombre": "Sur SRL", "ruc": "80055555-1"}]
    r1 = importar.importar_terceros(con, filas)
    r2 = importar.importar_terceros(con, filas)
    assert r1["importados"] == 2 and r2["importados"] == 0
    assert len(terceros.listar(con)) == 2


# ---------------- saldos iniciales ----------------
def test_saldos_iniciales_cuadrados(con):
    r = importar.importar_saldos_iniciales(con, "2026-01-01", [
        {"cuenta": "5720", "debe": "25000000", "haber": "0"},
        {"cuenta": "4300", "debe": "8000000", "haber": "0"},
        {"cuenta": "4000", "debe": "0", "haber": "12000000"},
        {"cuenta": "1000", "debe": "0", "haber": "21000000"},
    ])
    assert r["importados"] == 1 and r["diferencia_ajuste"] == 0
    bc = reportes.balance_comprobacion(con)
    assert bc["cuadra"]
    saldo_banco = reportes.mayor(con, "5720")["saldo"]
    assert saldo_banco == 25_000_000


def test_saldos_iniciales_descuadre_va_a_ajuste(con):
    r = importar.importar_saldos_iniciales(con, "2026-01-01", [
        {"cuenta": "5720", "saldo": "10000000"},
        {"cuenta": "1000", "saldo": "-9000000"},
    ])
    assert r["diferencia_ajuste"] == 1_000_000     # 10M debe - 9M haber
    assert reportes.balance_comprobacion(con)["cuadra"]
    assert reportes.mayor(con, "1200")["saldo"] != 0   # el ajuste quedó en 1200


def test_no_dos_aperturas(con):
    importar.importar_saldos_iniciales(con, "2026-01-01", [
        {"cuenta": "5720", "saldo": "1000000"}, {"cuenta": "1000", "saldo": "-1000000"}])
    with pytest.raises(ErrorImportacion):
        importar.importar_saldos_iniciales(con, "2026-01-01", [
            {"cuenta": "5720", "saldo": "1"}, {"cuenta": "1000", "saldo": "-1"}])


# ---------------- asientos ----------------
def test_importar_asientos_agrupa_por_grupo(con):
    r = importar.importar_asientos(con, [
        {"grupo": "1", "fecha": "2026-02-01", "concepto": "Gasto internet", "cuenta": "6280",
         "debe": "450000", "haber": "0", "centro": ""},
        {"grupo": "1", "fecha": "2026-02-01", "concepto": "Gasto internet", "cuenta": "5720",
         "debe": "0", "haber": "450000"},
        {"grupo": "2", "fecha": "2026-02-02", "concepto": "Malo", "cuenta": "5720",
         "debe": "100", "haber": "0"},   # no cuadra
    ])
    assert r["importados"] == 1 and len(r["errores"]) == 1
    assert len(asientos.listar(con, incluir_anulados=False)) == 1


# ---------------- facturas ----------------
def test_importar_facturas_crea_tercero_si_falta(con):
    r = importar.importar_facturas(con, [
        {"tipo": "COMPRA", "ruc": "80055555-1", "tercero": "Servicios del Sur SRL",
         "numero": "001-001-0000123", "timbrado": "12345678", "fecha": "2026-02-05",
         "condicion": "CREDITO", "descripcion": "Mantenimiento", "cantidad": "1",
         "precio_unitario": "1650000", "iva": "0.10", "cuenta": "6280"},
    ])
    assert r["importados"] == 1 and not r["errores"]
    assert con.execute("SELECT COUNT(*) FROM factura").fetchone()[0] == 1
    assert con.execute("SELECT nombre FROM tercero WHERE nif='80055555-1'").fetchone()[0] \
        == "Servicios del Sur SRL"


def test_plantillas_disponibles():
    for k, filas in importar.PLANTILLAS.items():
        assert filas and ";" in filas[0]


@pytest.mark.parametrize("texto,esperado", [
    ("110.000", 110000.0), ("1.234.567", 1234567.0), ("1.234,50", 1234.5),
    ("12,5", 12.5), ("0.10", 0.10), ("1500", 1500.0), ("-2.000", -2000.0),
])
def test_num_entiende_punto_de_miles(texto, esperado):
    from contabilidad.importar import _num
    assert _num(texto) == esperado


@pytest.mark.parametrize("texto,esperado", [
    ("10", 0.10), ("5", 0.05), ("10%", 0.10), (0.05, 0.05), ("0", 0.0), (None, 0.10),
])
def test_tasa_de_iva_de_planilla(texto, esperado):
    from contabilidad.importar import _tasa
    assert _tasa(texto) == esperado
