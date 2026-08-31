import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, nomina, liquidaciones
from contabilidad import paraguay
from contabilidad.liquidaciones import ErrorLiquidacion
from contabilidad.plan_base import PLAN_BASE


def test_reglas_legales_paraguay():
    assert paraguay.dias_vacaciones(24) == 12       # < 5 años
    assert paraguay.dias_vacaciones(72) == 18       # 5-10 años
    assert paraguay.dias_vacaciones(150) == 30      # > 10 años
    assert paraguay.preaviso_dias(6) == 30
    assert paraguay.preaviso_dias(36) == 45
    assert paraguay.preaviso_dias(72) == 60
    assert paraguay.preaviso_dias(150) == 90
    assert paraguay.anios_indemnizables(30) == 2    # 2 años 6 meses -> 2 (fracción no > 6)
    assert paraguay.anios_indemnizables(31) == 3    # 2 años 7 meses -> 3
    assert paraguay.anios_indemnizables(18) == 1    # 1 año 6 meses -> 1
    assert paraguay.anios_indemnizables(19) == 2    # 1 año 7 meses -> 2


def test_vacaciones_genera_asiento(con):
    e = nomina.crear_empleado(con, "Juan", 3_000_000, fecha_ingreso="2022-01-01")
    vid = liquidaciones.registrar_vacaciones(con, e, "2026-01-06", "2026-01-21", "2026-01-05")
    v = con.execute("SELECT * FROM vacaciones WHERE id=?", (vid,)).fetchone()
    assert v["dias"] == 12
    assert v["importe"] == round(3_000_000 / 30 * 12)          # 1.200.000
    assert v["aporte_obrero"] == round(v["importe"] * 0.09)
    a = asientos.obtener(con, v["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["6430"][0] == v["importe"]
    assert movs["4650"][1] == v["liquido"]


def test_liquidacion_despido_injustificado(con):
    e = nomina.crear_empleado(con, "Ana", 4_000_000, fecha_ingreso="2022-07-01")
    lid = liquidaciones.calcular_liquidacion(
        con, e, "2026-06-30", "DESPIDO", preaviso_otorgado=False, dias_trabajados_mes=30)
    r = liquidaciones.recibo_liquidacion(con, lid)
    conceptos = r["conceptos"]
    assert "Indemnización por despido" in conceptos      # despido sin justa causa
    assert "Preaviso omitido" in conceptos               # no se otorgó preaviso
    assert conceptos["Salario proporcional"]["importe"] == 4_000_000
    aid = liquidaciones.contabilizar_liquidacion(con, lid)
    a = asientos.obtener(con, aid)
    td = round(sum(m["debe"] for m in a["movimientos"]), 2)
    th = round(sum(m["haber"] for m in a["movimientos"]), 2)
    assert td == th
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["6440"][0] > 0                            # indemnización + preaviso


def test_liquidacion_renuncia_sin_indemnizacion(con):
    e = nomina.crear_empleado(con, "Luis", 3_500_000, fecha_ingreso="2020-01-01")
    lid = liquidaciones.calcular_liquidacion(con, e, "2026-04-15", "RENUNCIA",
                                             dias_trabajados_mes=15)
    conceptos = liquidaciones.recibo_liquidacion(con, lid)["conceptos"]
    assert "Indemnización por despido" not in conceptos
    assert "Aguinaldo proporcional" in conceptos
    assert "Vacaciones proporcionales no gozadas" in conceptos


def test_no_recontabilizar_liquidacion(con):
    e = nomina.crear_empleado(con, "Eva", 3_000_000, fecha_ingreso="2023-01-01")
    lid = liquidaciones.calcular_liquidacion(con, e, "2026-05-31", "MUTUO")
    liquidaciones.contabilizar_liquidacion(con, lid)
    with pytest.raises(ErrorLiquidacion):
        liquidaciones.contabilizar_liquidacion(con, lid)


def test_irp_anual(con):
    # empleado con salario alto sujeto a IRP
    e = nomina.crear_empleado(con, "Gerente", 12_000_000, fecha_ingreso="2020-01-01",
                              regimen_irp=True)
    for m in range(1, 13):
        nid = nomina.calcular(con, e, f"2026-{m:02d}", f"2026-{m:02d}-28")
        nomina.contabilizar(con, nid)
    r = liquidaciones.liquidacion_irp_anual(con, e, 2026)
    assert r["renta_bruta_gravada"] == 12_000_000 * 12
    assert r["impuesto_liquidado"] > 0
    # las retenciones mensuales deberían aproximar el impuesto anual
    assert abs(r["saldo"]) < r["impuesto_liquidado"] * 0.1


def test_irp_contribuyente(con):
    # cliente persona física: registra ingresos y gastos del año
    asientos.registrar(con, "2026-03-10", "Honorarios cobrados",
                       [asientos.Linea("1000", debe=120_000_000),
                        asientos.Linea("7000", haber=120_000_000)])
    asientos.registrar(con, "2026-06-10", "Gastos del consultorio",
                       [asientos.Linea("6400", debe=30_000_000),
                        asientos.Linea("1000", haber=30_000_000)])
    r = liquidaciones.liquidacion_irp_contribuyente(con, 2026, aporte_ips=8_000_000,
                                                    anticipos=1_000_000)
    assert r["ingresos"]["trabajo"] == 120_000_000
    assert r["deducciones"]["gastos"] == 30_000_000
    assert r["renta_neta_trabajo"] == 82_000_000        # 120 - 30 - 8
    # escala marginal: 50M@8% + 32M@9% = 4.0M + 2.88M
    assert r["impuesto_trabajo"] == 6_880_000
    assert r["saldo"] == 5_880_000 and r["resultado"] == "A PAGAR"
    assert r["es_contribuyente"] is True and r["formulario"] == "515"


def test_ddjj_irp_con_detalle_y_familiares(con):
    asientos.registrar(con, "2026-03-10", "Honorarios",
                       [asientos.Linea("1000", debe=90_000_000), asientos.Linea("7000", haber=90_000_000)])
    asientos.registrar(con, "2026-06-10", "Gastos consultorio",
                       [asientos.Linea("6400", debe=20_000_000), asientos.Linea("1000", haber=20_000_000)])
    liquidaciones.familiar_agregar(con, "Juan Pérez hijo", "HIJO/A", ci="7.123.456")
    d = liquidaciones.ddjj_irp(con, 2026)
    assert d["formulario"] == "515"
    assert any(x["cuenta"].startswith("7") for x in d["detalle_ingresos"])
    assert any(x["cuenta"].startswith("6") for x in d["detalle_egresos"])
    assert len(d["familiares"]) == 1 and d["familiares"][0]["parentesco"] == "HIJO/A"
    liquidaciones.familiar_eliminar(con, d["familiares"][0]["id"])
    assert liquidaciones.familiares_cargo(con) == []


def test_irp_contribuyente_override(con):
    r = liquidaciones.liquidacion_irp_contribuyente(
        con, 2026, ingresos_trabajo=40_000_000, gastos_deducibles=0, aporte_ips=0)
    assert r["impuesto_trabajo"] == 3_200_000
    assert r["es_contribuyente"] is False        # 40M < umbral 80M


def test_anticipos_ire(con):
    from contabilidad import anticipos
    # impuesto IRE 2025: resultado 100M * 10% = 10M -> cuota 2.5M
    asientos.registrar(con, "2025-05-01", "venta 25",
                       [asientos.Linea("1000", debe=200_000_000), asientos.Linea("7000", haber=200_000_000)])
    asientos.registrar(con, "2025-07-01", "gasto 25",
                       [asientos.Linea("6400", debe=100_000_000), asientos.Linea("1000", haber=100_000_000)])
    p = anticipos.plan(con, 2026, "IRE")
    assert len(p) == 4 and p[0]["monto"] == 2_500_000
    assert anticipos.plan(con, 2026, "IRE")[0]["monto"] == 2_500_000   # idempotente

    anticipos.pagar(con, p[0]["id"], "2026-05-14")
    anticipos.pagar(con, p[1]["id"], "2026-07-14")
    assert anticipos.pagados_del_anio(con, 2026, "IRE") == 5_000_000

    # la liquidación anual descuenta los anticipos pagados sin pasarlos a mano
    asientos.registrar(con, "2026-03-01", "venta 26",
                       [asientos.Linea("1000", debe=300_000_000), asientos.Linea("7000", haber=300_000_000)])
    r = liquidaciones.liquidacion_ire(con, 2026)
    assert r["impuesto_liquidado"] == 30_000_000
    assert r["creditos"]["anticipos"] == 5_000_000
    assert r["saldo"] == 25_000_000


def test_ire_simple(con):
    asientos.registrar(con, "2026-04-01", "ventas",
                       [asientos.Linea("1000", debe=200_000_000), asientos.Linea("7000", haber=200_000_000)])
    asientos.registrar(con, "2026-06-01", "gastos",
                       [asientos.Linea("6400", debe=100_000_000), asientos.Linea("1000", haber=100_000_000)])
    r = liquidaciones.liquidacion_ire(con, 2026, regimen="ire_simple")
    # menor entre (200-100)=100M y 30% de 200M = 60M -> 60M
    assert r["renta_neta_imponible"] == 60_000_000
    assert r["impuesto_liquidado"] == 6_000_000
    assert r["formulario"] == "501"


def test_ire_anual(con):
    asientos.registrar(con, "2026-05-10", "Ventas del ejercicio",
                       [asientos.Linea("1000", debe=500_000_000),
                        asientos.Linea("7000", haber=500_000_000)])
    asientos.registrar(con, "2026-07-10", "Gastos operativos",
                       [asientos.Linea("6400", debe=380_000_000),
                        asientos.Linea("1000", haber=380_000_000)])
    r = liquidaciones.liquidacion_ire(con, 2026, ajustes_no_deducibles=20_000_000,
                                      anticipos=5_000_000)
    assert r["resultado_contable"] == 120_000_000
    assert r["renta_neta_imponible"] == 140_000_000       # 120 + 20 no deducibles
    assert r["impuesto_liquidado"] == 14_000_000          # 10%
    assert r["saldo"] == 9_000_000 and r["resultado"] == "A PAGAR"
    assert r["formulario"] == "500"
