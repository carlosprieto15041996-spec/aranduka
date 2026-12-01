"""Manual Maestro v3 — D1 (plan paraguayo), D2 (EEFF Form. 158) y D3 (REOP)."""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import load_workbook

from contabilidad import config, export_excel, plan_py


def test_equivalencias_numeracion_paraguaya(con):
    py = plan_py.equivalencias(con)
    assert plan_py.subgrupo("5720", "ACTIVO") == "1.1"         # bancos: activo corriente
    assert plan_py.subgrupo("2170", "ACTIVO") == "1.2"         # equipos: no corriente
    assert plan_py.subgrupo("5500", "PASIVO") == "2.2"         # préstamos a largo plazo
    assert plan_py.subgrupo("7000", "INGRESO") == "4.1"
    assert plan_py.subgrupo("6100", "GASTO") == "5.1"
    assert plan_py.subgrupo("6400", "GASTO") == "5.2"
    assert py["5720"].startswith("1.1.") and py["6400"].startswith("5.2.")
    raiz = {"ACTIVO": "1", "PASIVO": "2", "PATRIMONIO": "3", "INGRESO": "4", "GASTO": "5"}
    for c in con.execute("SELECT codigo, naturaleza FROM cuenta"):
        assert py[c["codigo"]].split(".")[0] == raiz[c["naturaleza"]], c["codigo"]
    # imputables: código único
    imp = [py[r["codigo"]] for r in con.execute("SELECT codigo FROM cuenta WHERE imputable = 1")]
    assert len(imp) == len(set(imp))
    # un código fijado a mano manda
    con.execute("UPDATE cuenta SET codigo_py = '1.1.01.001' WHERE codigo = '5720'")
    assert plan_py.equivalencias(con)["5720"] == "1.1.01.001"


def test_plan_de_cuentas_exporta_codigo_py(con):
    wb = load_workbook(io.BytesIO(export_excel.plan_cuentas(con)))
    textos = {c.value for row in wb.active.iter_rows() for c in row if c.value}
    assert "Código PY" in textos


def test_eeff_dnit_tiene_las_hojas_de_la_rg_49_2014(con):
    config.set(con, "fe_ruc", "80012345-0")
    wb = load_workbook(io.BytesIO(export_excel.eeff_dnit(con, "2026-01-01", "2026-12-31")))
    assert wb.sheetnames == ["Balance General", "Estado de Resultados", "Flujo de Efectivo",
                             "Variación del PN", "Revalúo y Depreciación", "Notas"]
    notas = " ".join(str(c.value) for row in wb["Notas"].iter_rows() for c in row if c.value)
    assert "RG DNIT 49/2026" in notas
    assert export_excel.nombre_archivo_eeff(con) == "80012345EF"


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
