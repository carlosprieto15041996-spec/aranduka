"""Manual Maestro v3 — D1 (plan paraguayo), D2 (EEFF Form. 158) y D3 (REOP)."""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import load_workbook

from contabilidad import config, export_excel


def test_plan_de_cuentas_exporta_codigo_py(con):
    wb = load_workbook(io.BytesIO(export_excel.plan_cuentas(con)))
    textos = {c.value for row in wb.active.iter_rows() for c in row if c.value}
    assert "Código PY" in textos and "1.01.01.003" in textos      # Bancos (5720)


def test_reop_mensual_un_renglon_por_trabajador(con):
    from contabilidad import nomina
    e = nomina.crear_empleado(con, "Ana Pérez", 3_000_000, ci="1234567", cargo="Cajera",
                              fecha_ingreso="2025-03-01")
    nomina.calcular(con, e, "2026-10", "2026-10-31")
    wb = load_workbook(io.BytesIO(export_excel.reop_mensual(con, "2026-10-01")))
    vals = [c.value for row in wb.active.iter_rows() for c in row]
    assert "1234567" in vals and "Ana Pérez" in vals and "Cajera" in vals


def test_libros_oficiales_foliados(con):
    config.set(con, "libro_folio_inicial", "57")
    for fn in (export_excel.libro_diario, export_excel.libro_mayor):
        ws = load_workbook(io.BytesIO(fn(con))).active
        assert ws.page_setup.firstPageNumber == 57 and ws.page_setup.useFirstPageNumber
        assert "Folio" in (ws.oddFooter.center.text or "")
