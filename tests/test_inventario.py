import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, inventario, reportes
from contabilidad.inventario import ErrorInventario
from contabilidad.plan_base import PLAN_BASE


def test_promedio_movil(con):
    pid = inventario.crear_producto(con, "A", "Art A", "PROMEDIO")
    inventario.entrada(con, pid, "2026-01-01", 10, 2.00)      # 10 @ 2.00 -> valor 20
    inventario.entrada(con, pid, "2026-01-05", 10, 4.00)      # +10 @ 4.00 -> 20u, valor 60, cm 3.00
    assert inventario.coste_medio(con, pid) == 3.0
    mov = inventario.salida(con, pid, "2026-01-10", 5)        # 5 @ 3.00 -> 15
    m = con.execute("SELECT valor, coste_unit FROM movimiento_stock WHERE id=?", (mov,)).fetchone()
    assert m["valor"] == -15.0 and m["coste_unit"] == 3.0
    v = inventario.valoracion(con, pid)["productos"][0]
    assert v["cantidad"] == 15 and v["valor"] == 45.0


def test_fifo(con):
    pid = inventario.crear_producto(con, "B", "Art B", "FIFO")
    inventario.entrada(con, pid, "2026-01-01", 10, 2.00)
    inventario.entrada(con, pid, "2026-01-05", 10, 5.00)
    mov = inventario.salida(con, pid, "2026-01-10", 12)   # 10@2 + 2@5 = 20 + 10 = 30
    m = con.execute("SELECT valor FROM movimiento_stock WHERE id=?", (mov,)).fetchone()
    assert m["valor"] == -30.0
    v = inventario.valoracion(con, pid)["productos"][0]
    assert v["cantidad"] == 8 and v["valor"] == 40.0    # 8 @ 5.00
    # lote 1 agotado, lote 2 con 8 restantes
    lotes = con.execute("SELECT cantidad_restante FROM lote WHERE producto_id=? ORDER BY id", (pid,)).fetchall()
    assert [round(l[0], 4) for l in lotes] == [0.0, 8.0]


def test_stock_insuficiente(con):
    pid = inventario.crear_producto(con, "C", "Art C")
    inventario.entrada(con, pid, "2026-01-01", 5, 1.0)
    with pytest.raises(ErrorInventario):
        inventario.salida(con, pid, "2026-01-02", 6)


def test_asientos_entrada_salida(con):
    pid = inventario.crear_producto(con, "D", "Art D", "PROMEDIO")
    e = inventario.entrada(con, pid, "2026-01-01", 10, 3.0, contrapartida="5720")
    ae = asientos.obtener(con, con.execute("SELECT asiento_id FROM movimiento_stock WHERE id=?", (e,)).fetchone()[0])
    me = {m["cuenta"]: (m["debe"], m["haber"]) for m in ae["movimientos"]}
    assert me["3000"] == (30.0, 0.0) and me["5720"] == (0.0, 30.0)
    s = inventario.salida(con, pid, "2026-01-02", 4)
    as_ = asientos.obtener(con, con.execute("SELECT asiento_id FROM movimiento_stock WHERE id=?", (s,)).fetchone()[0])
    ms = {m["cuenta"]: (m["debe"], m["haber"]) for m in as_["movimientos"]}
    assert ms["6100"] == (12.0, 0.0) and ms["3000"] == (0.0, 12.0)


def test_cuadre_contable(con):
    pid = inventario.crear_producto(con, "E", "Art E")
    inventario.entrada(con, pid, "2026-01-01", 100, 1.5, contrapartida="5720")
    inventario.salida(con, pid, "2026-01-10", 30)
    c = inventario.cuadre_contable(con)
    assert c["cuadra"] and c["valor_inventario"] == 105.0 and c["saldo_contable"] == 105.0


def test_ajuste_merma(con):
    pid = inventario.crear_producto(con, "F", "Art F", "PROMEDIO")
    inventario.entrada(con, pid, "2026-01-01", 10, 2.0, contrapartida="5720")
    inventario.ajuste(con, pid, "2026-01-31", 9)   # merma de 1 unidad @ 2.0
    p = inventario.obtener(con, pid)
    assert round(p["stock_cantidad"], 4) == 9.0 and p["stock_valor"] == 18.0
    er = reportes.estado_resultados(con)
    assert er["total_gastos"] == 2.0   # la merma va a 6100


def test_bajo_minimo(con):
    pid = inventario.crear_producto(con, "G", "Art G", stock_minimo=20)
    inventario.entrada(con, pid, "2026-01-01", 5, 1.0)
    bm = inventario.bajo_minimo(con)
    assert len(bm) == 1 and bm[0]["sku"] == "G"


def test_valoracion_a_fecha(con):
    pid = inventario.crear_producto(con, "H", "Art H", "PROMEDIO")
    inventario.entrada(con, pid, "2026-01-01", 10, 2.0)
    inventario.entrada(con, pid, "2026-02-01", 10, 4.0)
    v_ene = inventario.valoracion(con, pid, a_fecha="2026-01-15")["productos"][0]
    assert v_ene["cantidad"] == 10 and v_ene["valor"] == 20.0
    v_feb = inventario.valoracion(con, pid, a_fecha="2026-02-15")["productos"][0]
    assert v_feb["cantidad"] == 20 and v_feb["valor"] == 60.0


def test_error_con_commit_false_no_deshace_el_trabajo_de_quien_llama(con, monkeypatch):
    """Regresión: entrada/salida/ajuste hacían rollback aunque los llamara otra
    operación con commit=False, borrando lo que esa operación ya había hecho."""
    pid = inventario.crear_producto(con, "TX-1", "Prod", "PROMEDIO")
    con.execute("INSERT INTO tercero (tipo, nombre) VALUES ('PROVEEDOR', 'Pendiente')")

    def falla(*a, **k):
        raise RuntimeError("falla simulada")
    monkeypatch.setattr(inventario, "_aplicar_stock", falla)
    with pytest.raises(RuntimeError):
        inventario.entrada(con, pid, "2026-01-01", 1, 1000, commit=False)
    # lo de quien llama sigue en su transacción (él decide comitear o no)
    assert con.execute("SELECT COUNT(*) FROM tercero WHERE nombre = 'Pendiente'").fetchone()[0] == 1
