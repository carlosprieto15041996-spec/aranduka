import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import (conectar, inicializar, cuentas, asientos, terceros, facturas,
                          notas, libros_fiscales as lf)
from contabilidad.facturas import Item
from contabilidad.notas import ErrorNota
from contabilidad.plan_base import PLAN_BASE


@pytest.fixture
def venta(con):
    cli = terceros.crear(con, "CLIENTE", "Aurora SA", nif="80012345-6")
    fid = facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-01-15",
                             [Item("Mercadería", 11_000_000, 1, 0.10)], condicion="CREDITO")
    return cli, fid


def test_nc_venta_reduce_credito_y_revierte(con, venta):
    cli, fid = venta
    nid = notas.registrar(con, "NC", "VENTA", cli, "001-001-9000001", "2026-01-20",
                          [Item("Devolución parcial", 2_200_000, 1, 0.10)],
                          factura_id=fid, motivo="DEVOLUCION")
    n = notas.obtener(con, nid)
    assert n["total"] == 2_200_000 and n["iva_10"] == 200_000
    a = asientos.obtener(con, n["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["7000"] == (2_000_000, 0)      # revierte venta
    assert movs["4750"] == (200_000, 0)        # revierte IVA débito
    assert movs["4300"] == (0, 2_200_000)      # baja el crédito
    # el documento de cartera bajó de 11.0M a 8.8M
    doc = con.execute("SELECT importe FROM documento WHERE id=?", (n["documento_id"],)).fetchone()
    assert doc["importe"] == 8_800_000


def test_nd_venta_aumenta_credito(con, venta):
    cli, fid = venta
    nid = notas.registrar(con, "ND", "VENTA", cli, "001-001-9000002", "2026-01-25",
                          [Item("Intereses por mora", 550_000, 1, 0.10)],
                          factura_id=fid, motivo="INTERESES")
    a = asientos.obtener(con, notas.obtener(con, nid)["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["4300"][0] == 550_000
    assert movs["7000"][1] == 500_000 and movs["4750"][1] == 50_000


def test_nc_no_supera_factura(con, venta):
    cli, fid = venta
    with pytest.raises(ErrorNota):
        notas.registrar(con, "NC", "VENTA", cli, "N1", "2026-01-20",
                        [Item("x", 20_000_000, 1, 0.10)], factura_id=fid)


def test_varias_nc_juntas_no_superan_la_factura(con, venta):
    """Regresión: cada NC se comparaba sola contra la factura; dos NC de 6M
    sobre una factura de 11M pasaban y la venta quedaba negativa."""
    cli, fid = venta
    notas.registrar(con, "NC", "VENTA", cli, "N1", "2026-01-20",
                    [Item("x", 6_000_000, 1, 0.10)], factura_id=fid)
    with pytest.raises(ErrorNota, match="superarían"):
        notas.registrar(con, "NC", "VENTA", cli, "N2", "2026-01-21",
                        [Item("x", 6_000_000, 1, 0.10)], factura_id=fid)
    # lo que queda sí se puede acreditar
    notas.registrar(con, "NC", "VENTA", cli, "N3", "2026-01-21",
                    [Item("x", 5_000_000, 1, 0.10)], factura_id=fid)


def test_nota_sobre_factura_anulada_se_rechaza(con, venta):
    """Regresión: una ND sobre una factura anulada volvía a poner el documento
    de cartera en PENDIENTE (deuda resucitada)."""
    cli, fid = venta
    facturas.anular(con, fid)
    with pytest.raises(ErrorNota, match="anulada"):
        notas.registrar(con, "ND", "VENTA", cli, "N9", "2026-01-25",
                        [Item("Intereses", 550_000, 1, 0.10)], factura_id=fid)


def test_nc_compra(con):
    prov = terceros.crear(con, "PROVEEDOR", "Sur SRL", nif="80055555-1")
    fid = facturas.registrar(con, "COMPRA", prov, "002-001-0000010", "2026-01-10",
                             [Item("Insumos", 4_400_000, 1, 0.10)], condicion="CREDITO", cuenta="6000")
    nid = notas.registrar(con, "NC", "COMPRA", prov, "002-001-9000010", "2026-01-14",
                          [Item("Descuento por pronto pago", 440_000, 1, 0.10)],
                          factura_id=fid, motivo="DESCUENTO", cuenta="6000")
    a = asientos.obtener(con, notas.obtener(con, nid)["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["4000"][0] == 440_000         # baja la deuda
    assert movs["6000"][1] == 400_000         # revierte gasto
    assert movs["4700"][1] == 40_000          # revierte IVA crédito


def test_libro_iva_incluye_notas(con, venta):
    cli, fid = venta
    notas.registrar(con, "NC", "VENTA", cli, "NC1", "2026-01-20",
                    [Item("Devolución", 2_200_000, 1, 0.10)], factura_id=fid)
    notas.registrar(con, "ND", "VENTA", cli, "ND1", "2026-01-22",
                    [Item("Intereses", 1_100_000, 1, 0.10)], factura_id=fid)
    v = lf.libro_iva_ventas(con)
    # factura 10M + ND 1M - NC 2M = 9M gravado ; IVA 1M + 0.1M - 0.2M = 0.9M
    assert v["totales"]["gravado_10"] == 9_000_000
    assert v["totales"]["iva_10"] == 900_000
    docs = sorted(f["doc"] for f in v["filas"])
    assert docs == ["FAC", "NC", "ND"]

    r = lf.resumen_iva(con)
    assert r["debito_fiscal"] == 900_000


def test_falla_a_mitad_no_deja_asiento_huerfano(con, venta, monkeypatch):
    """Si la nota falla después de crear el asiento, se revierte todo."""
    cli, fid = venta
    diario_antes = con.execute("SELECT COUNT(*) c FROM asiento").fetchone()["c"]
    doc_antes = con.execute("SELECT d.importe FROM documento d JOIN factura f ON f.documento_id=d.id "
                            "WHERE f.id=?", (fid,)).fetchone()["importe"]
    # forzar el fallo justo después del asiento, al insertar la nota
    import contabilidad.notas as _n
    real = _n._registrar_cuerpo
    monkeypatch.setattr(_n, "_registrar_cuerpo",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        notas.registrar(con, "NC", "VENTA", cli, "NC-FALLA", "2026-01-20",
                        [Item("x", 1_100_000, 1, 0.10)], factura_id=fid)
    monkeypatch.setattr(_n, "_registrar_cuerpo", real)
    assert con.execute("SELECT COUNT(*) c FROM asiento").fetchone()["c"] == diario_antes
    doc_despues = con.execute("SELECT d.importe FROM documento d JOIN factura f ON f.documento_id=d.id "
                              "WHERE f.id=?", (fid,)).fetchone()["importe"]
    assert doc_despues == doc_antes           # el documento no quedó tocado
    # y se puede volver a intentar con el mismo número
    nid = notas.registrar(con, "NC", "VENTA", cli, "NC-FALLA", "2026-01-20",
                          [Item("x", 1_100_000, 1, 0.10)], factura_id=fid)
    assert notas.obtener(con, nid)["numero"] == "NC-FALLA"


def test_anular_nota_revierte(con, venta):
    cli, fid = venta
    nid = notas.registrar(con, "NC", "VENTA", cli, "NC1", "2026-01-20",
                          [Item("Devolución", 1_100_000, 1, 0.10)], factura_id=fid)
    aid = notas.obtener(con, nid)["asiento_id"]
    notas.anular(con, nid)
    assert notas.obtener(con, nid)["estado"] == "ANULADA"
    assert asientos.obtener(con, aid)["anulado"] == 1
    # el documento vuelve al total de la factura
    doc = con.execute("SELECT d.importe FROM documento d JOIN factura f ON f.documento_id=d.id "
                      "WHERE f.id=?", (fid,)).fetchone()
    assert doc["importe"] == 11_000_000
