import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, activos, centros, reportes
from contabilidad.asientos import Linea
from contabilidad.activos import ErrorActivo
from contabilidad.plan_base import PLAN_BASE


# ---------------- centros de costo ----------------
def test_asiento_con_centro_y_reporte(con):
    centros.crear(con, "VENTAS", "Departamento de ventas")
    centros.crear(con, "ADMIN", "Administración")
    asientos.registrar(con, "2026-01-10", "Sueldo vendedor", [
        Linea("6400", debe=3_000_000, centro="VENTAS"), Linea("5720", haber=3_000_000)])
    asientos.registrar(con, "2026-01-10", "Sueldo administrativo", [
        Linea("6400", debe=2_000_000, centro="ADMIN"), Linea("5720", haber=2_000_000)])
    asientos.registrar(con, "2026-01-15", "Venta (ventas)", [
        Linea("5720", debe=8_000_000), Linea("7050", haber=8_000_000, centro="VENTAS")])

    r = centros.resultado_por_centro(con, "2026-01-01", "2026-12-31")
    porc = {c["centro"]: c for c in r["centros"]}
    assert porc["VENTAS"]["ingresos"] == 8_000_000
    assert porc["VENTAS"]["gastos"] == 3_000_000
    assert porc["VENTAS"]["resultado"] == 5_000_000
    assert porc["ADMIN"]["resultado"] == -2_000_000
    assert r["total"]["resultado"] == 3_000_000


def test_movimientos_sin_centro_van_a_sin_asignar(con):
    asientos.registrar(con, "2026-02-01", "Gasto genérico", [
        Linea("6290", debe=500_000), Linea("5720", haber=500_000)])
    r = centros.resultado_por_centro(con)
    assert any(c["centro"] == "SIN ASIGNAR" and c["gastos"] == 500_000 for c in r["centros"])


def test_anular_preserva_centro(con):
    centros.crear(con, "OP", "Operaciones")
    aid = asientos.registrar(con, "2026-01-05", "x", [
        Linea("6290", debe=100_000, centro="OP"), Linea("5720", haber=100_000)])
    # el inverso hereda el centro de costo
    nid = asientos.anular(con, aid)
    movs = asientos.obtener(con, nid)["movimientos"]
    assert any(m["cuenta"] == "6290" and m["centro_costo"] == "OP" for m in movs)
    # ambos asientos quedan anulados -> el centro no computa
    r = centros.resultado_por_centro(con)
    assert not [c for c in r["centros"] if c["centro"] == "OP"]


# ---------------- activos fijos ----------------
def test_depreciacion_lineal(con):
    aid = activos.alta_activo(con, "Notebook", "2026-01-01", 6_000_000, 36,
                              cuenta_activo="2170", contrapartida="5720", generar_asiento=True)
    r = activos.depreciar_periodo(con, 2026, 1)
    assert r["total"] == round(6_000_000 / 36)          # ~166.667
    a = asientos.obtener(con, r["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["6800"][0] == r["total"] and movs["2800"][1] == r["total"]

    # segundo mes
    r2 = activos.depreciar_periodo(con, 2026, 2)
    lib = activos.libro_activos(con, "2026-02-28")
    fila = lib["activos"][0]
    assert fila["depreciacion_acumulada"] == r["total"] + r2["total"]
    assert fila["valor_neto"] == round(6_000_000 - fila["depreciacion_acumulada"], 2)


def test_no_depreciar_dos_veces_mismo_periodo(con):
    activos.alta_activo(con, "Escritorio", "2026-01-01", 1_800_000, 60, cuenta_activo="2180")
    r1 = activos.depreciar_periodo(con, 2026, 3)
    r2 = activos.depreciar_periodo(con, 2026, 3)
    assert r1["total"] > 0 and r2["total"] == 0 and r2["asiento_id"] is None


def test_no_depreciar_antes_del_alta(con):
    activos.alta_activo(con, "Impresora", "2026-06-01", 900_000, 36, cuenta_activo="2170")
    r = activos.depreciar_periodo(con, 2026, 3)   # marzo, antes de junio
    assert r["total"] == 0


def test_baja_activo_con_perdida(con):
    aid = activos.alta_activo(con, "Vehículo", "2026-01-01", 30_000_000, 60,
                              cuenta_activo="2190", contrapartida="5720", generar_asiento=True)
    activos.depreciar_periodo(con, 2026, 1)
    activos.depreciar_periodo(con, 2026, 2)
    res = activos.baja_activo(con, aid, "2026-03-15", valor_venta=25_000_000)
    # la baja devenga además la depreciación parcial de marzo (15 de 31 días),
    # el período que depreciar_periodo todavía no había procesado
    cuota = round(30_000_000 / 60)
    parcial_marzo = round(cuota * 15 / 31)
    assert res["valor_neto"] == round(30_000_000 - 2 * cuota - parcial_marzo, 2)
    assert res["resultado"] < 0   # se vendió por debajo del valor neto
    a = asientos.obtener(con, res["asiento_id"])
    td = round(sum(m["debe"] for m in a["movimientos"]), 2)
    th = round(sum(m["haber"] for m in a["movimientos"]), 2)
    assert td == th
    assert con.execute("SELECT estado FROM activo_fijo WHERE id=?", (aid,)).fetchone()[0] == "BAJA"


def test_mejora_aumenta_valor_y_vida_util(con):
    aid = activos.alta_activo(con, "Camión", "2026-01-01", 60_000_000, 60,
                              cuenta_activo="2190", contrapartida="5720", generar_asiento=True)
    activos.depreciar_periodo(con, 2026, 1)   # cuota = 1.000.000
    r = activos.registrar_mejora(con, aid, "2026-02-01", 12_000_000,
                                 contrapartida="5720", extender_vida_util_meses=12)
    assert r["valor_alta_nuevo"] == 72_000_000
    assert r["vida_util_meses"] == 72
    a = asientos.obtener(con, r["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["2190"][0] == 12_000_000 and movs["5720"][1] == 12_000_000
    # la depreciación futura recalcula sobre el nuevo valor/vida útil
    r2 = activos.depreciar_periodo(con, 2026, 2)
    assert r2["total"] == round(72_000_000 / 72)


def test_mejora_rechaza_activo_dado_de_baja(con):
    aid = activos.alta_activo(con, "Notebook", "2026-01-01", 3_000_000, 36, cuenta_activo="2170")
    activos.baja_activo(con, aid, "2026-02-01")
    with pytest.raises(ErrorActivo):
        activos.registrar_mejora(con, aid, "2026-03-01", 500_000, contrapartida="5720")


def test_reconciliacion_fiscal_ajuste_ire(con):
    aid = activos.alta_activo(con, "Maquinaria", "2026-01-01", 12_000_000, 60,
                              cuenta_activo="2170")   # contable: 5 años -> 200.000/mes
    activos.fijar_vida_util_fiscal(con, aid, 24)      # fiscal (SET): 2 años -> 500.000/mes
    for mes in range(1, 13):
        activos.depreciar_periodo(con, 2026, mes)
    r = activos.reconciliacion_fiscal(con, 2026)
    fila = r["activos"][0]
    assert fila["depreciacion_contable"] == 2_400_000   # 12 * 200.000
    assert fila["depreciacion_fiscal"] == 6_000_000     # 12 * 500.000
    assert fila["diferencia"] == -3_600_000
    assert r["ajuste_ire"] == -3_600_000   # la contable depreció de menos frente a la fiscal


def test_reconciliacion_fiscal_ignora_activos_sin_vida_util_fiscal(con):
    activos.alta_activo(con, "Escritorio", "2026-01-01", 1_000_000, 60, cuenta_activo="2170")
    r = activos.reconciliacion_fiscal(con, 2026)
    assert r["activos"] == [] and r["ajuste_ire"] == 0


def test_libro_activos_totales(con):
    activos.alta_activo(con, "A", "2026-01-01", 1_000_000, 10, cuenta_activo="2170")
    activos.alta_activo(con, "B", "2026-01-01", 2_000_000, 10, cuenta_activo="2180")
    activos.depreciar_periodo(con, 2026, 1)
    lib = activos.libro_activos(con, "2026-01-31")
    assert lib["total_origen"] == 3_000_000
    assert lib["total_depreciacion"] == 300_000
    assert lib["total_neto"] == 2_700_000


# ---------------- depreciación acelerada ----------------
@pytest.mark.parametrize("metodo,esperado", [
    ("SUMA_DIGITOS", [4_000_000, 3_000_000, 2_000_000, 1_000_000]),
    ("SALDO_DECRECIENTE", [5_000_000, 2_500_000, 1_250_000, 1_250_000]),
    ("LINEAL", [2_500_000] * 4),
])
def test_cuadro_por_metodo(metodo, esperado):
    filas = activos.cuadro_depreciacion(10_000_000, 48, metodo=metodo)
    assert [f["depreciacion"] for f in filas] == esperado
    assert filas[-1]["valor_libros"] == 0


def test_saldo_decreciente_respeta_residual():
    filas = activos.cuadro_depreciacion(10_000_000, 60, valor_residual=1_000_000,
                                        metodo="SALDO_DECRECIENTE")
    assert filas[0]["depreciacion"] == 4_000_000          # 2/5 del valor en libros
    assert filas[-1]["valor_libros"] == 1_000_000
    assert all(f["valor_libros"] >= 1_000_000 for f in filas)


def test_metodo_acelerado_pide_anios_enteros(con):
    with pytest.raises(ErrorActivo):
        activos.alta_activo(con, "X", "2026-01-01", 1_000_000, 30, metodo="SUMA_DIGITOS")
    with pytest.raises(ErrorActivo):
        activos.alta_activo(con, "X", "2026-01-01", 1_000_000, 36, metodo="OTRO")


def test_depreciacion_mensual_suma_digitos_cierra_exacto(con):
    aid = activos.alta_activo(con, "Camión", "2026-01-01", 12_000_000, 36,
                              cuenta_activo="2190", metodo="SUMA_DIGITOS")
    for i in range(36):
        anio, mes = 2026 + i // 12, i % 12 + 1
        activos.depreciar_periodo(con, anio, mes)
    deps = [r["importe"] for r in con.execute(
        "SELECT importe FROM depreciacion WHERE activo_fijo_id = ? ORDER BY periodo", (aid,))]
    assert len(deps) == 36
    assert round(sum(deps[:12]), 2) == pytest.approx(6_000_000, abs=1)    # 3/6
    assert round(sum(deps[12:24]), 2) == pytest.approx(4_000_000, abs=1)  # 2/6
    assert round(sum(deps), 2) == 12_000_000
    lib = {a["id"]: a for a in activos.libro_activos(con, "2028-12-31")["activos"]}
    assert lib[aid]["valor_neto"] == 0 and lib[aid]["metodo"] == "SUMA_DIGITOS"
    # no deprecia más allá de la vida útil
    assert activos.depreciar_periodo(con, 2029, 1)["total"] == 0


def test_reconciliacion_fiscal_incluye_acelerados(con):
    activos.alta_activo(con, "Máquina", "2026-01-01", 12_000_000, 48, metodo="SALDO_DECRECIENTE")
    for mes in range(1, 13):
        activos.depreciar_periodo(con, 2026, mes)
    r = activos.reconciliacion_fiscal(con, 2026)
    assert len(r["activos"]) == 1
    fila = r["activos"][0]
    assert fila["metodo"] == "SALDO_DECRECIENTE"
    assert fila["depreciacion_contable"] == pytest.approx(6_000_000, abs=1)
    assert fila["depreciacion_fiscal"] == 3_000_000                   # lineal 4 años
    assert r["ajuste_ire"] == pytest.approx(3_000_000, abs=1)


def test_baja_parcial_usa_la_cuota_del_metodo(con):
    aid = activos.alta_activo(con, "PC", "2026-01-01", 2_400_000, 24, metodo="SUMA_DIGITOS")
    r = activos.baja_activo(con, aid, "2026-01-31")
    # primer año: 2/3 de 2.400.000 = 1.600.000 -> 133.333 por mes
    assert r["valor_neto"] == pytest.approx(2_400_000 - 133_333.33, abs=1)
