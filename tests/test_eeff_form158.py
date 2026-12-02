"""Planilla de estados financieros para el Form. 158 (Manual Maestro D2)."""
import io

from openpyxl import load_workbook

from contabilidad import activos, asientos, config, eeff_form158, export_excel
from contabilidad.asientos import Linea


def _cargar(con):
    config.set(con, "fe_ruc", "80012345")
    config.set(con, "fe_dv", "6")
    asientos.registrar(con, "2025-01-02", "Capital inicial", [
        Linea("5720", debe=10_000_000), Linea("1000", haber=10_000_000)], abrir_ejercicio=True)
    asientos.registrar(con, "2025-06-10", "Venta 2025", [
        Linea("5720", debe=2_200_000), Linea("7000", haber=2_000_000),
        Linea("4750", haber=200_000)], abrir_ejercicio=True)
    asientos.registrar(con, "2026-02-01", "Venta 2026", [
        Linea("5720", debe=5_500_000), Linea("7000", haber=5_000_000),
        Linea("4750", haber=500_000)], abrir_ejercicio=True)
    asientos.registrar(con, "2026-03-31", "Alquiler", [
        Linea("6210", debe=1_000_000), Linea("5720", haber=1_000_000)])
    activos.alta_activo(con, "Notebook", "2026-01-15", 6_000_000, 48,
                        categoria="Equipos", contrapartida="5720", generar_asiento=True)
    for m in range(1, 13):
        activos.depreciar_periodo(con, 2026, m)


def _libro(con):
    return load_workbook(io.BytesIO(eeff_form158.generar(con, "2026-01-01", "2026-12-31")))


def test_nombre_de_archivo_ruc_sin_dv(con):
    config.set(con, "fe_ruc", "80012345")
    assert export_excel.nombre_archivo(con, "eeff-form158") == "80012345EF.xlsx"
    assert export_excel.nombre_archivo(con, "libro-iva") == "libro-iva.xlsx"


def test_tiene_las_seis_hojas_de_la_rg_49_14(con):
    _cargar(con)
    wb = _libro(con)
    assert wb.sheetnames == ["Balance General", "Estado de Resultados", "Flujo de Efectivo",
                             "Variación del Patrimonio", "Revalúo y Depreciación",
                             "Notas a los EEFF"]


def _valores(ws, col):
    return {ws.cell(r, 2).value: ws.cell(r, col).value for r in range(1, ws.max_row + 1)
            if ws.cell(r, 2).value}


def test_balance_usa_codigos_py_y_es_comparativo(con):
    _cargar(con)
    ws = _libro(con)["Balance General"]
    codigos = {ws.cell(r, 1).value for r in range(1, ws.max_row + 1)}
    assert "1.01.01.003" in codigos       # Bancos (5720)
    assert "5720" not in codigos
    actual, anterior = _valores(ws, 3), _valores(ws, 4)
    # 2025: 10M capital + 2,2M de la venta
    assert anterior["Bancos c/c"] == 12_200_000
    # 2026: + 5,5M venta − 1M alquiler − 6M notebook
    assert actual["Bancos c/c"] == 10_700_000
    # comprobación por fórmula en ambos ejercicios
    assert actual["Comprobación (activo − pasivo − patrimonio = 0)"].startswith("=C")


def test_resultados_separa_venta_costo_y_gastos(con):
    _cargar(con)
    ws = _libro(con)["Estado de Resultados"]
    v = _valores(ws, 3)
    ant = _valores(ws, 4)
    nombres = {ws.cell(r, 2).value for r in range(1, ws.max_row + 1)}
    assert "4.01 Ingresos operativos" in nombres and "UTILIDAD BRUTA" in nombres
    ventas = [k for k in v if k and k.startswith("Ventas de merc")][0]
    assert v[ventas] == 5_000_000 and ant[ventas] == 2_000_000
    assert v["Alquileres"] == 1_000_000
    assert v["Depreciación de bienes de uso"] == 1_500_000


def test_cuadro_de_bienes_de_uso(con):
    _cargar(con)
    ws = _libro(con)["Revalúo y Depreciación"]
    fila = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "Notebook")
    enc = {ws.cell(r, c).value: c for r in range(1, fila) for c in range(1, 15)
           if ws.cell(r, c).value}
    assert ws.cell(fila, enc["Altas"]).value == 6_000_000
    assert ws.cell(fila, enc["Valor al inicio"]).value == 0
    assert ws.cell(fila, enc["Dep. del ejercicio"]).value == 1_500_000
    assert str(ws.cell(fila, enc["Valor neto al cierre"]).value).startswith("=")


def test_flujo_y_patrimonio(con):
    _cargar(con)
    wb = _libro(con)
    flujo = {wb["Flujo de Efectivo"].cell(r, 1).value: wb["Flujo de Efectivo"].cell(r, 2).value
             for r in range(1, wb["Flujo de Efectivo"].max_row + 1)}
    assert flujo["(−) Adquisición de bienes de uso"] == -6_000_000
    assert flujo["Variación real de caja y bancos (control)"] == -1_500_000
    pn = wb["Variación del Patrimonio"]
    filas = [pn.cell(r, 1).value for r in range(1, pn.max_row + 1)]
    assert "Saldos al 2025-12-31" in filas and "Saldos al 2026-12-31" in filas


def test_notas_tienen_ruc_y_composicion(con):
    _cargar(con)
    ws = _libro(con)["Notas a los EEFF"]
    textos = " ".join(str(ws.cell(r, c).value) for r in range(1, ws.max_row + 1)
                      for c in (1, 2) if ws.cell(r, c).value)
    assert "RUC 80012345-6" in textos
    assert "Disponibilidades" in textos and "Bienes de uso" in textos
    assert "[completar por el contador]" in textos
    assert "2.01.03 Deudas fiscales" in textos
    assert ". 3.01 Capital" in textos
    assert "RG DNIT 49/2026" in textos            # utilidades y reservas       # grupo por el código PY padre


def test_clase_y_grupo_entiende_las_dos_numeraciones():
    from contabilidad.eeff_form158 import _clase_grupo, _rubro_bg
    assert _clase_grupo("5.03.01") == (5, 3, True)      # financieros (manual)
    assert _clase_grupo("5.4.01") == (5, 4, False)      # financieros (anterior)
    assert _clase_grupo("6620") is None
    assert _rubro_bg({"py": "1.01.01.003"}, {}) == "1.01"
    assert _rubro_bg({"py": "1.2.1.01"}, {}) == "1.02"  # código viejo dejado a mano
    assert _rubro_bg({"py": "3.03.02"}, {}) == "3"
