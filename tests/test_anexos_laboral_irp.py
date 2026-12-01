"""Manual Maestro D3: Libro de Información Laboral (MTESS) y anexo de egresos del IRP."""
import io

from openpyxl import load_workbook

from contabilidad import anexos_laboral_irp as al, config, export_excel, facturas, nomina, terceros
from contabilidad.facturas import Item


def _hoja(data, nombre):
    ws = load_workbook(io.BytesIO(data))[nombre]
    return [[c for c in fila] for fila in ws.iter_rows(min_row=6, values_only=True)]


def test_libro_laboral_marca_meses_sin_liquidar(con):
    config.set(con, "mtess_numero_patronal", "123456")
    e = nomina.crear_empleado(con, "Ana Pérez", 3_000_000, ci="1234567",
                              fecha_ingreso="2026-02-10", cargo="Cajera")
    nomina.calcular(con, e, "2026-02", "2026-02-28",
                    {"dias_trabajados": 19, "horas_extra_diurnas": 4})
    nomina.calcular(con, e, "2026-03", "2026-03-31")
    data = al.libro_informacion_laboral(con, "2026-01-01")
    caratula = _hoja(data, "Carátula")
    assert ["N° patronal (REOP)", "123456"] == [x for x in caratula[2] if x is not None]

    det = _hoja(data, "Detalle mensual")
    cab = det[0]
    feb = next(f for f in det if f[0] == "Febrero")
    assert feb[cab.index("Días")] == 19
    assert feb[cab.index("Horas extra")] == 4
    assert feb[cab.index("Estado")] == "Liquidado"
    abril = next(f for f in det if f[0] == "Abril")
    assert abril[cab.index("Estado")] == "SIN LIQUIDAR"
    assert not any(f[0] == "Enero" for f in det)        # todavía no había ingresado

    ctrl = {f[0]: f[3] for f in _hoja(data, "Control de los 12 meses")[1:] if f[0]}
    assert ctrl["Enero"] == "Sin personal"
    assert ctrl["Marzo"] == "Completo"
    assert ctrl["Abril"] == "Faltan 1"

    altas = _hoja(data, "Altas y bajas")
    assert any(f[1] == "Alta" and f[3] == "Ana Pérez" for f in altas)


def test_categoria_irp_por_texto():
    assert al.categoria_irp("Gastos médicos", "Sanatorio Italiano")[0] == "Salud"
    assert al.categoria_irp(None, "Colegio San José")[0] == "Educación"
    assert al.categoria_irp("Combustibles y lubricantes", "Petropar")[0] == "Movilidad"
    assert al.categoria_irp("Varios", "Juan")[0].startswith("Otros")


def test_anexo_egresos_irp_resume_por_categoria(con):
    p1 = terceros.crear(con, "PROVEEDOR", "Farmacia Catedral SA", "80011111-1")
    p2 = terceros.crear(con, "PROVEEDOR", "Juan sin RUC")
    facturas.registrar(con, "COMPRA", p1, "001-001-0000001", "2026-05-02",
                       [Item("Medicamentos", 110_000)])
    facturas.registrar(con, "COMPRA", p2, "12", "2026-06-02", [Item("Varios", 55_000)])
    facturas.registrar(con, "COMPRA", p1, "001-001-0000002", "2025-05-02",
                       [Item("Medicamentos", 99_000)])
    data = export_excel.DISPONIBLES["irp-egresos"][0](con, "2026-01-01", None)
    det = _hoja(data, "Egresos por comprobante")
    cab = det[0]
    filas = [f for f in det[1:] if f[0] and f[0] != "TOTALES"]
    assert len(filas) == 2                     # solo el año pedido
    farm = next(f for f in filas if f[1] == "Farmacia Catedral SA")
    assert farm[cab.index("Categoría (editable)")] == "Salud"
    assert farm[cab.index("Control del comprobante (art. 27)")] == "OK"
    juan = next(f for f in filas if f[1] == "Juan sin RUC")
    assert "sin RUC" in juan[cab.index("Control del comprobante (art. 27)")]
    res = _hoja(data, "Resumen por categoría")
    salud = next(f for f in res if f[0] == "Salud")
    assert str(salud[3]).startswith("=SUMIF('Egresos por comprobante'!")
