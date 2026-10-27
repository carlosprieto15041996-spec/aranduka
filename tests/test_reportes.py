import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import asientos, reportes, terceros, facturas
from contabilidad.asientos import Linea
from contabilidad.facturas import Item


def _operacion_base(con):
    """Mismo escenario que tests/test_cierre.py::_operacion_base: 100M de
    capital, una venta y una compra de contado con IVA, y un alquiler pagado.
    saldo final de caja/bancos esperado: 103.600.000."""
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


def test_flujo_efectivo_indirecto_cuadra_con_la_caja_real(con):
    _operacion_base(con)
    f = reportes.flujo_efectivo(con, "2026-01-01", "2026-12-31")
    assert f["cuadra"]
    assert f["variacion_caja_real"] == 103_600_000
    # operativo: 11M cobrado - 4.4M pagado - 3M alquiler = 3.6M (neto de que
    # el resultado ya excluye el IVA y el capital de trabajo lo recompone)
    assert f["operativo"]["total"] == 3_600_000
    assert f["operativo"]["resultado_neto"] == 3_000_000
    # inversión: sin activos fijos en el período
    assert f["inversion"]["total"] == 0
    # financiación: el aporte de capital de 100M
    assert f["financiacion"]["total"] == 100_000_000
    assert f["flujo_neto_periodo"] == 103_600_000


def test_flujo_efectivo_con_depreciacion_no_monetaria(con):
    from contabilidad import activos
    _operacion_base(con)
    # aporte de un bien como capital (no monetario): compra de activo fijo e
    # ingreso de capital se cancelan en la reconciliación de caja, como debe ser
    activos.alta_activo(con, "Notebook", "2026-01-01", 3_600_000, 36,
                        cuenta_activo="2170", contrapartida="1000", generar_asiento=True)
    activos.depreciar_periodo(con, 2026, 1)
    f = reportes.flujo_efectivo(con, "2026-01-01", "2026-01-31")
    # la depreciación es un gasto sin salida de caja: no debería afectar el
    # flujo operativo de este mes (se suma de vuelta lo que restó el resultado)
    assert f["operativo"]["depreciacion"] == round(3_600_000 / 36, 2)
    assert f["cuadra"]


def test_estado_patrimonio_refleja_capital_y_resultado(con):
    from contabilidad import cierre
    _operacion_base(con)
    cierre.regularizar(con, 2026)
    ep = reportes.estado_patrimonio(con, "2026-01-01", "2026-12-31")
    por_nombre = {c["componente"]: c for c in ep["componentes"]}
    assert por_nombre["Capital"]["saldo_final"] == 100_000_000
    assert por_nombre["Capital"]["saldo_inicial"] == 0
    assert por_nombre["Resultado del ejercicio"]["saldo_final"] == 3_000_000
    assert ep["total_final"] == 103_000_000


def test_reportes_del_año_no_dan_cero_despues_de_regularizar(con):
    """Regresión: flujo de efectivo y estado de patrimonio tomaban el resultado
    sin `sin_regularizacion`, así que un año ya regularizado daba resultado 0
    y el flujo dejaba de cuadrar con la caja."""
    from contabilidad import cierre
    _operacion_base(con)
    cierre.regularizar(con, 2026)
    f = reportes.flujo_efectivo(con, "2026-01-01", "2026-12-31")
    assert f["operativo"]["resultado_neto"] == 3_000_000
    assert f["cuadra"]
    ep = reportes.estado_patrimonio(con, "2026-01-01", "2026-12-31")
    assert ep["resultado_periodo"] == 3_000_000


def test_balance_general_clasifica_pasivo_largo_plazo(con):
    asientos.registrar(con, "2026-01-05", "Préstamo largo plazo", [
        Linea("5720", debe=50_000_000), Linea("5500", haber=50_000_000)])
    asientos.registrar(con, "2026-01-06", "Préstamo corto plazo", [
        Linea("5720", debe=10_000_000), Linea("5200", haber=10_000_000)])
    bal = reportes.balance_general(con, "2026-12-31")
    por_cuenta = {p["cuenta"]: p for p in bal["pasivo"]}
    assert por_cuenta["5500"]["clasificacion"] == "no_corriente"
    assert por_cuenta["5200"]["clasificacion"] == "corriente"
    assert bal["pasivo_no_corriente"] == 50_000_000
    assert bal["pasivo_corriente"] == 10_000_000


def test_balance_general_agrupa_por_cuenta_padre(con):
    _operacion_base(con)
    bal = reportes.balance_general(con, "2026-12-31")
    grupo_disponibilidades = next(g for g in bal["grupos"]["activo"] if g["cuenta"] == "57")
    assert grupo_disponibilidades["es_grupo"]
    assert grupo_disponibilidades["importe"] == 103_600_000
    hijo_5720 = next(h for h in grupo_disponibilidades["hijos"] if h["cuenta"] == "5720")
    assert not hijo_5720["es_grupo"]
    assert hijo_5720["importe"] == 103_600_000


def test_balance_comprobacion_incluye_grupos(con):
    _operacion_base(con)
    bc = reportes.balance_comprobacion(con, "2026-01-01", "2026-12-31")
    assert bc["cuadra"]
    assert "grupos" in bc and len(bc["grupos"]) > 0
