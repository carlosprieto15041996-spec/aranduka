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


def test_aguinaldo_proporcional_respeta_fecha_de_ingreso(con):
    # antes se contaba siempre desde el 1/1 del año de egreso, sin comparar
    # con la fecha de ingreso: un empleado que entra y sale el mismo año
    # cobraba como si hubiera trabajado desde enero
    e = nomina.crear_empleado(con, "Nuevo", 3_000_000, fecha_ingreso="2026-11-01")
    lid = liquidaciones.calcular_liquidacion(con, e, "2026-12-20", "RENUNCIA")
    conceptos = liquidaciones.recibo_liquidacion(con, lid)["conceptos"]
    # ~1,633 meses (1/11 a 20/12) de aguinaldo, NO ~11,633 meses desde enero
    esperado = round(3_000_000 * ((1 + 19 / 30) / 12))
    assert conceptos["Aguinaldo proporcional"]["importe"] == esperado
    assert conceptos["Aguinaldo proporcional"]["importe"] < 1_000_000


def test_liquidacion_no_explota_con_egreso_29_febrero(con):
    e = nomina.crear_empleado(con, "Bisiesto", 3_000_000, fecha_ingreso="2020-01-01")
    lid = liquidaciones.calcular_liquidacion(con, e, "2024-02-29", "RENUNCIA")
    assert lid  # no debe lanzar ValueError al construir "un año antes" de 29/feb


def test_vacaciones_exige_un_anio_de_antiguedad(con):
    # Ley del Trabajo art. 218: sin un año cumplido no hay vacaciones anuales
    e = nomina.crear_empleado(con, "Nuevo", 3_000_000, fecha_ingreso="2026-01-01")
    with pytest.raises(ErrorLiquidacion):
        liquidaciones.registrar_vacaciones(con, e, "2026-02-01", "2026-02-05", "2026-01-31")
    # pasando `dias` explícito (p. ej. un convenio particular) sí se puede
    vid = liquidaciones.registrar_vacaciones(con, e, "2026-02-01", "2026-02-02", "2026-01-31", dias=2)
    assert con.execute("SELECT dias FROM vacaciones WHERE id=?", (vid,)).fetchone()["dias"] == 2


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

    # el aguinaldo está exento de IRP: no debe sumar a la renta bruta gravada
    nomina.calcular_aguinaldo(con, e, 2026, "2026-12-20")
    r2 = liquidaciones.liquidacion_irp_anual(con, e, 2026)
    assert r2["renta_bruta_gravada"] == r["renta_bruta_gravada"]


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


def _resultado(con, anio, monto):
    asientos.registrar(con, f"{anio}-05-01", f"venta {anio}",
                       [asientos.Linea("1000", debe=monto), asientos.Linea("7000", haber=monto)])


def test_anticipos_ire_promedio_de_3_anios(con):
    """RG 123/2022: la base es el promedio del IRE de los 3 ejercicios anteriores."""
    from contabilidad import anticipos
    for anio in (2024, 2025, 2026):
        _resultado(con, anio, 400_000_000)          # IRE de cada año = 400M * 10% = 40M
    # promedio de los 3 = 40M -> cuota = 40M * 25% = 10M
    p = anticipos.plan(con, 2027, "IRE")
    assert len(p) == 4 and p[0]["monto"] == 10_000_000
    assert anticipos.plan(con, 2027, "IRE")[0]["monto"] == 10_000_000   # idempotente

    anticipos.pagar(con, p[0]["id"], "2027-05-14")
    anticipos.pagar(con, p[1]["id"], "2027-07-14")
    assert anticipos.pagados_del_anio(con, 2027, "IRE") == 20_000_000

    _resultado(con, 2027, 500_000_000)
    r = liquidaciones.liquidacion_ire(con, 2027)
    assert r["impuesto_liquidado"] == 50_000_000
    assert r["creditos"]["anticipos"] == 20_000_000
    assert r["saldo"] == 30_000_000


def test_anticipos_ire_exento_si_el_promedio_no_supera_el_umbral(con):
    """RG 123/2022: sin obligación de anticipar si el promedio de 3 años <= Gs 10M."""
    from contabilidad import anticipos
    _resultado(con, 2026, 100_000_000)               # IRE 2026 = 10M; 2024/2025 = 0 -> promedio 3.3M
    p = anticipos.plan(con, 2027, "IRE")
    assert all(c["monto"] == 0 for c in p)

    # un cliente grande igual: promedio muy por encima del umbral -> anticipa
    for anio in (2024, 2025):
        _resultado(con, anio, 600_000_000)
    assert anticipos.plan(con, 2027, "IRE")[0]["monto"] > 0


def test_anticipos_mora_sobre_cuota_vencida_sin_pagar(con):
    from contabilidad import anticipos
    for anio in (2024, 2025, 2026):
        _resultado(con, anio, 400_000_000)
    p = anticipos.plan(con, 2027, "IRE")   # cuota 1 vence 2027-05-15, monto 10M
    r = anticipos.mora(con, 2027, "IRE", a_fecha="2027-06-14")   # 30 días de atraso
    assert r["cuotas_vencidas"][0]["dias_atraso"] == 30
    c = r["cuotas_vencidas"][0]
    assert c["interes"] == round(10_000_000 * 0.015, 2)       # 1,5 %/mes, día por día
    assert c["multa"] == round(10_000_000 * 0.04, 2)          # hasta 1 mes de atraso: 4 %
    assert c["recargo"] == c["interes"] + c["multa"]
    assert r["total_recargo"] == r["cuotas_vencidas"][0]["recargo"]

    anticipos.pagar(con, p[0]["id"], "2027-05-14")   # pagada A TIEMPO: no genera mora
    r2 = anticipos.mora(con, 2027, "IRE", a_fecha="2027-06-14")
    assert all(c["id"] != p[0]["id"] for c in r2["cuotas_vencidas"])


def _resultado_neto(con, anio, ingreso, gasto):
    if ingreso:
        asientos.registrar(con, f"{anio}-05-01", f"venta {anio}",
                           [asientos.Linea("1000", debe=ingreso), asientos.Linea("7000", haber=ingreso)],
                           abrir_ejercicio=True)
    if gasto:
        asientos.registrar(con, f"{anio}-05-02", f"gasto {anio}",
                           [asientos.Linea("6290", debe=gasto), asientos.Linea("1000", haber=gasto)],
                           abrir_ejercicio=True)


def test_ire_compensa_perdida_de_ejercicios_anteriores(con):
    """art. 18 Ley 6380/2019 (casillas 96/100/101 del F.500): la pérdida
    fiscal se compensa hasta el 20% de la utilidad fiscal del ejercicio,
    y lo no compensado se traslada -- consumiendo primero la pérdida más
    vieja, porque es la que antes vence de la ventana de 5 años."""
    _resultado_neto(con, 2024, 0, 100_000_000)     # pérdida 2024 = 100M
    r24 = liquidaciones.confirmar_ire(con, 2024)
    assert r24["perdida_fiscal_ejercicio"] == 100_000_000
    assert r24["impuesto_liquidado"] == 0

    _resultado_neto(con, 2025, 200_000_000, 0)     # utilidad 2025 = 200M
    r25 = liquidaciones.liquidacion_ire(con, 2025)
    assert r25["perdida_arrastrable_anterior"] == 100_000_000
    assert r25["perdida_compensada"] == 40_000_000   # tope: 20% de 200M
    assert r25["perdida_trasladable"] == 60_000_000
    assert r25["renta_neta_imponible"] == 160_000_000
    assert r25["impuesto_liquidado"] == 16_000_000
    liquidaciones.confirmar_ire(con, 2025)
    # el remanente de 2024 quedó en 60M después de que 2025 consumiera 40M
    saldo_2024 = con.execute(
        "SELECT perdida_trasladable FROM ire_liquidacion WHERE anio=2024").fetchone()[0]
    assert saldo_2024 == 60_000_000

    _resultado_neto(con, 2026, 1_000_000_000, 0)   # utilidad grande: compensa el resto
    r26 = liquidaciones.liquidacion_ire(con, 2026)
    assert r26["perdida_arrastrable_anterior"] == 60_000_000   # no se duplica el remanente de 2024
    assert r26["perdida_compensada"] == 60_000_000
    assert r26["renta_neta_imponible"] == 940_000_000
    liquidaciones.confirmar_ire(con, 2026)
    for anio in (2024, 2025, 2026):
        saldo = con.execute(
            "SELECT perdida_trasladable FROM ire_liquidacion WHERE anio=?", (anio,)).fetchone()[0]
        assert saldo == 0


def test_ire_perdida_fuera_de_la_ventana_de_5_anios_no_se_arrastra(con):
    _resultado_neto(con, 2018, 0, 50_000_000)
    liquidaciones.confirmar_ire(con, 2018)
    _resultado_neto(con, 2024, 300_000_000, 0)   # 2024 - 2018 = 6 años: ya venció
    r = liquidaciones.liquidacion_ire(con, 2024)
    assert r["perdida_arrastrable_anterior"] == 0
    assert r["impuesto_liquidado"] == 30_000_000   # 10% de 300M, sin nada que compensar


def test_reabrir_ire_bloquea_si_un_ejercicio_posterior_ya_arrastro(con):
    _resultado_neto(con, 2024, 0, 100_000_000)
    liquidaciones.confirmar_ire(con, 2024)
    _resultado_neto(con, 2025, 200_000_000, 0)
    liquidaciones.confirmar_ire(con, 2025)
    with pytest.raises(ErrorLiquidacion, match="2025"):
        liquidaciones.reabrir_ire(con, 2024)
    liquidaciones.reabrir_ire(con, 2025)          # se reabre el más reciente primero
    liquidaciones.reabrir_ire(con, 2024)          # ahora sí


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


def test_liquidacion_final_sin_ips_sobre_aguinaldo(con):
    """Regresión: la liquidación final cobraba IPS sobre el aguinaldo
    proporcional, que no lleva aporte (igual que el aguinaldo de fin de año)."""
    e = nomina.crear_empleado(con, "Rosa", 3_000_000, fecha_ingreso="2020-01-01")
    lid = liquidaciones.calcular_liquidacion(con, e, "2026-06-30", "RENUNCIA",
                                             dias_trabajados_mes=30)
    r = liquidaciones.recibo_liquidacion(con, lid)
    c = r["conceptos"]
    base = c["Salario proporcional"]["importe"] + c["Vacaciones proporcionales no gozadas"]["importe"]
    assert c["Aguinaldo proporcional"]["importe"] > 0
    assert r["liquidacion"]["aporte_obrero"] == round(base * 0.09)


def test_credito_que_no_se_puede_leer_se_avisa(con, monkeypatch):
    """Regresión: si fallaba la lectura de anticipos o retenciones, el IRE/IRP los
    tomaba como 0 en silencio (saldo a pagar inflado sin explicación)."""
    from contabilidad import anticipos

    def roto(*a, **k):
        raise RuntimeError("tabla rota")
    monkeypatch.setattr(anticipos, "pagados_del_anio", roto)
    for r in (liquidaciones.liquidacion_ire(con, 2026),
              liquidaciones.liquidacion_irp_contribuyente(con, 2026)):
        assert r["creditos"]["anticipos"] == 0
        assert any("anticipos" in a and "tabla rota" in a for a in r["avisos"])
    assert liquidaciones.liquidacion_ire(con, 2026, anticipos=0)["avisos"] == []



def test_multa_por_mora_escalonada():
    from contabilidad import anticipos
    assert anticipos.multa_mora(0) == 0
    assert anticipos.multa_mora(10) == 0.04
    assert anticipos.multa_mora(45) == 0.06
    assert anticipos.multa_mora(85) == 0.08
    assert anticipos.multa_mora(110) == 0.10
    assert anticipos.multa_mora(200) == 0.12
