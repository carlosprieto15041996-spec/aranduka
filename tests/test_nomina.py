import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, nomina, config
from contabilidad.nomina import ErrorNomina
from contabilidad.paraguay import Empleado, Novedades, ParametrosPY, calcular_nomina, irp_retencion_mensual
from contabilidad.plan_base import PLAN_BASE


PAR = ParametrosPY(salario_minimo=2_798_309, ips_obrero=0.09, ips_patronal=0.165,
                   jornada_mensual_horas=208)


def test_config_moneda_por_defecto_es_guaranies(con):
    assert config.get(con, "moneda") == "PYG"
    assert config.decimales(con) == 0
    assert config.get(con, "pais") == "PY"


def test_get_muchos_una_consulta(con):
    config.set(con, "moneda_simbolo", "G$")
    d = config.get_muchos(con, ["moneda", "moneda_simbolo", "no_existe_x"])
    assert d == {"moneda": "PYG", "moneda_simbolo": "G$", "no_existe_x": None}
    assert config.get_muchos(con, []) == {}


def test_calculo_basico_ips():
    emp = Empleado(salario_base=3_000_000)
    r = calcular_nomina(emp, Novedades(), PAR)
    assert r["total_devengado"] == 3_000_000
    assert r["base_ips"] == 3_000_000
    assert r["aporte_obrero"] == 270_000       # 9%
    assert r["aporte_patronal"] == 495_000     # 16,5%
    assert r["liquido"] == 2_730_000


def test_horas_extra_y_bonificacion_familiar():
    emp = Empleado(salario_base=2_600_000, hijos=2)
    nov = Novedades(horas_extra_diurnas=10)
    r = calcular_nomina(emp, nov, PAR)
    valor_hora = 2_600_000 / 208
    extra = round(10 * valor_hora * 1.5)
    bonif = round(2 * 2_798_309 * 0.05)
    assert any(l["codigo"] == "HED" and l["importe"] == extra for l in r["lineas"])
    assert any(l["codigo"] == "BFA" and l["importe"] == bonif for l in r["lineas"])
    # la bonificación familiar no es imponible para IPS
    assert r["base_ips"] == 2_600_000 + extra
    assert r["total_devengado"] == 2_600_000 + extra + bonif


def test_bonificacion_familiar_exenta_de_irp():
    # antes la retención mensual de IRP usaba total_devengado (que SÍ suma la
    # BFA), inconsistente con liquidacion_irp_anual (que la excluye) —
    # sobre-retenía todo el año a cualquier empleado con hijos bajo IRP
    emp = Empleado(salario_base=12_000_000, hijos=3, regimen_irp=True)
    r = calcular_nomina(emp, Novedades(), PAR)
    bfa = round(3 * 2_798_309 * 0.05)
    linea_irp = next(l for l in r["lineas"] if l["codigo"] == "IRP")
    renta_gravada_correcta = 12_000_000 - r["aporte_obrero"]   # sin BFA
    assert linea_irp["base"] == renta_gravada_correcta
    assert linea_irp["base"] != 12_000_000 + bfa - r["aporte_obrero"]


def test_sin_ips_si_no_aporta():
    r = calcular_nomina(Empleado(salario_base=3_000_000, aporta_ips=False), Novedades(), PAR)
    assert r["aporte_obrero"] == 0 and r["aporte_patronal"] == 0
    assert r["liquido"] == 3_000_000


def test_irp_escala_progresiva():
    # renta mensual 5.000.000 -> anual 60.000.000 -> 8% de 50M + 9% de 10M = 4.900.000 /12
    assert irp_retencion_mensual(5_000_000) == round(4_900_000 / 12)
    assert irp_retencion_mensual(3_000_000) == round((36_000_000 * 0.08) / 12)


def test_ciclo_nomina_contabiliza_cuadrado(con):
    emp = nomina.crear_empleado(con, "Juan Giménez", 3_000_000, ci="1234567", hijos=1)
    nid = nomina.calcular(con, emp, "2026-01", "2026-02-05")
    r = nomina.recibo(con, nid)
    assert r["nomina"]["estado"] == "CALCULADA"

    asiento_id = nomina.contabilizar(con, nid)
    a = asientos.obtener(con, asiento_id)
    td = round(sum(m["debe"] for m in a["movimientos"]), 2)
    th = round(sum(m["haber"] for m in a["movimientos"]), 2)
    assert td == th
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    n = nomina._nomina(con, nid)
    obrero = con.execute("SELECT importe FROM nomina_linea WHERE nomina_id=? AND codigo='IPS-O'",
                         (nid,)).fetchone()["importe"]
    assert movs["4650"][1] == n["liquido"]                       # líquido a pagar
    assert movs["4760"][1] == obrero + n["aporte_patronal"]      # IPS obrero + patronal
    assert movs["6420"][0] == n["aporte_patronal"]
    assert movs["6400"][0] == n["total_devengado"]

    pago = nomina.pagar(con, nid, "2026-02-05")
    assert nomina._nomina(con, nid)["estado"] == "PAGADA"
    ap = asientos.obtener(con, pago)
    apm = {m["cuenta"]: (m["debe"], m["haber"]) for m in ap["movimientos"]}
    assert apm["4650"][0] == n["liquido"] and apm["5720"][1] == n["liquido"]


def test_no_recontabilizar_ni_duplicar_periodo(con):
    emp = nomina.crear_empleado(con, "Ana López", 2_800_000)
    nomina.calcular(con, emp, "2026-01", "2026-02-05")
    with pytest.raises(ErrorNomina):
        nomina.calcular(con, emp, "2026-01", "2026-02-05")


def test_anular_nomina_revierte(con):
    emp = nomina.crear_empleado(con, "Ana López", 2_800_000)
    nid = nomina.calcular(con, emp, "2026-01", "2026-02-05")
    aid = nomina.contabilizar(con, nid)
    nomina.anular(con, nid)
    assert nomina._nomina(con, nid)["estado"] == "ANULADA"
    assert asientos.obtener(con, aid)["anulado"] == 1


def test_otras_deducciones_no_quedan_como_sueldo_impago(con):
    """Regresión: el embargo/cuota iba a 4650 junto al líquido; al pagar el
    líquido, 4650 quedaba con saldo como si se le debiera sueldo al empleado."""
    emp = nomina.crear_empleado(con, "Ana", 3_000_000, fecha_ingreso="2025-01-01")
    nid = nomina.calcular(con, emp, "2026-03", "2026-03-31", {"otras_deducciones": 200_000})
    nomina.contabilizar(con, nid)
    nomina.pagar(con, nid, "2026-03-31")
    saldo = lambda c: round(con.execute(
        "SELECT COALESCE(SUM(m.debe - m.haber), 0) FROM movimiento m JOIN asiento a "
        "ON a.id = m.asiento_id WHERE a.anulado = 0 AND m.cuenta = ?", (c,)).fetchone()[0], 2)
    assert saldo("4650") == 0
    assert saldo("4660") == -200_000


def test_anular_nomina_no_oculta_un_asiento_que_no_se_pudo_revertir(con, monkeypatch):
    emp = nomina.crear_empleado(con, "Ana López", 2_800_000)
    nid = nomina.calcular(con, emp, "2026-01", "2026-02-05")
    aid = nomina.contabilizar(con, nid)

    def falla(*a, **k):
        raise asientos.ErrorAsiento("El período está cerrado")
    monkeypatch.setattr(asientos, "anular", falla)
    with pytest.raises(ErrorNomina, match="cerrado"):
        nomina.anular(con, nid)
    assert nomina._nomina(con, nid)["estado"] == "CONTABILIZADA"
    assert asientos.obtener(con, aid)["anulado"] == 0


def test_aguinaldo_un_doceavo(con):
    emp = nomina.crear_empleado(con, "Carlos Ruiz", 3_600_000)
    for m in range(1, 13):
        nomina.calcular(con, emp, f"2026-{m:02d}", f"2026-{m:02d}-28")
    ag = nomina.calcular_aguinaldo(con, emp, 2026, "2026-12-20")
    n = nomina._nomina(con, ag)
    assert n["tipo"] == "AGUINALDO"
    assert n["liquido"] == 3_600_000        # 12 * 3.600.000 / 12
    aid = nomina.contabilizar(con, ag)
    a = asientos.obtener(con, aid)
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["6410"][0] == 3_600_000 and movs["4650"][1] == 3_600_000


def test_aguinaldo_masivo(con):
    e1 = nomina.crear_empleado(con, "Ana", 3_000_000)
    e2 = nomina.crear_empleado(con, "Beto", 4_800_000)
    for m in range(1, 13):
        nomina.calcular(con, e1, f"2026-{m:02d}", f"2026-{m:02d}-28")
        nomina.calcular(con, e2, f"2026-{m:02d}", f"2026-{m:02d}-28")
    pre = nomina.resumen_aguinaldo(con, 2026)
    assert pre["pendientes"] == 2 and pre["total"] == 3_000_000 + 4_800_000
    r = nomina.generar_aguinaldos(con, 2026, "2026-12-20")
    assert r["creados"] == 2
    assert nomina.generar_aguinaldos(con, 2026, "2026-12-20")["creados"] == 0   # idempotente
    post = nomina.resumen_aguinaldo(con, 2026)
    assert post["pendientes"] == 0 and all(x["generado"] for x in post["empleados"])


def test_planilla_ips_y_libro_sueldos(con):
    e1 = nomina.crear_empleado(con, "Emp Uno", 3_000_000)
    e2 = nomina.crear_empleado(con, "Emp Dos", 4_000_000)
    nomina.calcular(con, e1, "2026-01", "2026-02-05")
    nomina.calcular(con, e2, "2026-01", "2026-02-05")
    p = nomina.planilla_ips(con, "2026-01")
    assert p["total_base"] == 7_000_000
    assert p["total_obrero"] == round(7_000_000 * 0.09)
    assert p["total_patronal"] == round(7_000_000 * 0.165)
    assert p["total_a_ingresar"] == p["total_obrero"] + p["total_patronal"]
    ls = nomina.libro_sueldos(con, "2026-01")
    assert len(ls["empleados"]) == 2
    assert ls["totales"]["total_devengado"] == 7_000_000


def test_salario_bajo_minimo_rechaza_salvo_override(con):
    with pytest.raises(ErrorNomina, match="mínimo"):
        nomina.crear_empleado(con, "Medio Turno", 1_000_000)
    eid = nomina.crear_empleado(con, "Medio Turno", 1_000_000, permitir_bajo_minimo=True)
    assert nomina.obtener_empleado(con, eid)["salario_base"] == 1_000_000


def test_liquidacion_masiva_calcula_contabiliza_y_paga(con):
    e1 = nomina.crear_empleado(con, "Ana", 3_000_000)
    e2 = nomina.crear_empleado(con, "Beto", 4_000_000)
    pre = nomina.resumen_mes(con, "2026-03")
    assert pre["pendientes"] == 2

    r = nomina.calcular_mes(con, "2026-03", "2026-03-05")
    assert r["creados"] == 2 and not r["errores"]
    # es idempotente: correr de nuevo no duplica, solo omite a los ya calculados
    r2 = nomina.calcular_mes(con, "2026-03", "2026-03-05")
    assert r2["creados"] == 0 and r2["omitidos"] == 2

    rc = nomina.contabilizar_mes(con, "2026-03")
    assert rc["contabilizadas"] == 2 and not rc["errores"]

    rp = nomina.pagar_mes(con, "2026-03", "2026-03-10")
    assert rp["pagadas"] == 2 and not rp["errores"]

    for eid in (e1, e2):
        nid = con.execute("SELECT id FROM nomina WHERE empleado_id=? AND periodo='2026-03'",
                          (eid,)).fetchone()["id"]
        assert nomina._nomina(con, nid)["estado"] == "PAGADA"


def test_saldo_vacaciones_devengadas_menos_tomadas(con):
    from contabilidad import liquidaciones
    emp = nomina.crear_empleado(con, "Con Antigüedad", 3_000_000, fecha_ingreso="2020-01-01")
    saldo = liquidaciones.saldo_vacaciones(con, emp, a_fecha="2026-01-01")
    assert saldo["antiguedad_meses"] > 60   # más de 5 años -> 18 días/año
    assert saldo["dias_tomados"] == 0
    assert saldo["dias_pendientes"] == saldo["dias_devengados"]

    liquidaciones.registrar_vacaciones(con, emp, "2025-01-10", "2025-01-22", "2025-01-05",
                                       dias=12, generar_asiento=False)
    saldo2 = liquidaciones.saldo_vacaciones(con, emp, a_fecha="2026-01-01")
    assert saldo2["dias_tomados"] == 12
    assert saldo2["dias_pendientes"] == round(saldo["dias_devengados"] - 12, 2)
