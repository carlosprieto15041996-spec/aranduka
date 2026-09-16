import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import cartera, config, reportes, retenciones, terceros, marangatu
from contabilidad.facturas import Item
from contabilidad import facturas


@pytest.fixture
def datos(con):
    config.set(con, "es_agente_retencion", "1")
    prov = terceros.crear(con, "PROVEEDOR", "Servicios ACME", nif="80011122-3")
    cli = terceros.crear(con, "CLIENTE", "Comercial Aurora", nif="80012345-6")
    facturas.registrar(con, "COMPRA", prov, "002-001-0000050", "2026-02-05",
                       [Item("Logística", 11_000_000, 1, 0.10)],
                       timbrado="87654321", condicion="CREDITO", cuenta="6290")
    facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-02-08",
                       [Item("Servicio", 5_500_000, 1, 0.10)],
                       timbrado="12345678", condicion="CREDITO")
    return {"prov": prov, "cli": cli}


def test_calcular_usa_tasa_configurada(con):
    r = retenciones.calcular(con, iva_factura=1_000_000)
    assert r["iva"] == 300_000 and r["tasa_iva"] == 0.30


def test_pago_con_retencion_practicada(con, datos):
    doc = facturas.obtener(con, 1)["documento_id"]
    ret = retenciones.calcular(con, iva_factura=1_000_000)      # IVA de la compra
    cartera.aplicar(con, doc, 11_000_000, "2026-02-10", "banco",
                    retencion_iva=ret["iva"], ret_numero="001-001-0000009", ret_timbrado="80088888")
    filas = retenciones.listar(con, sentido="PRACTICADA")
    assert len(filas) == 1
    f = filas[0]
    assert f["tipo"] == "IVA" and f["importe"] == 300_000 and f["tasa"] == 0.30
    assert f["base"] == 1_000_000 and f["asiento_auto"] == 0
    # el documento queda saldado por el importe bruto; el banco recibió el neto
    d = con.execute("SELECT estado FROM documento WHERE id = ?", (doc,)).fetchone()
    assert d["estado"] == "SALDADO"
    assert reportes.balance_comprobacion(con)["cuadra"]


def test_cobro_con_retencion_sufrida(con, datos):
    doc = facturas.obtener(con, 2)["documento_id"]
    cartera.aplicar(con, doc, 5_500_000, "2026-02-12", "banco",
                    retencion_iva=150_000, ret_numero="R-77")
    f = retenciones.listar(con, sentido="SUFRIDA")[0]
    assert f["importe"] == 150_000
    # 4770 (retención de IVA sufrida) quedó con saldo deudor
    saldo = con.execute(
        "SELECT COALESCE(SUM(debe-haber),0) FROM movimiento WHERE cuenta='4770'").fetchone()[0]
    assert saldo == 150_000
    assert reportes.balance_comprobacion(con)["cuadra"]


def test_retencion_standalone_y_anular(con, datos):
    ids = retenciones.registrar(con, "PRACTICADA", datos["prov"], "2026-02-15",
                                ret_iva=90_000, numero="001-001-0000010")
    assert len(ids) == 1
    assert reportes.balance_comprobacion(con)["cuadra"]
    retenciones.anular(con, ids[0], "2026-02-16")
    assert retenciones.listar(con)[0]["estado"] == "ANULADA"
    assert reportes.balance_comprobacion(con)["cuadra"]   # asiento revertido


def test_registrar_no_deja_asiento_huerfano_si_falla(con, datos):
    # antes, _asiento(..., commit=commit) comiteaba el asiento ANTES del
    # INSERT INTO retencion; si ese INSERT fallaba después (acá, por una FK
    # a un documento inexistente), el asiento ya quedaba comiteado y huérfano
    antes = con.execute("SELECT COUNT(*) FROM asiento").fetchone()[0]
    with pytest.raises(Exception):
        retenciones.registrar(con, "PRACTICADA", datos["prov"], "2026-02-15",
                              ret_iva=90_000, documento_id=999_999)
    despues = con.execute("SELECT COUNT(*) FROM asiento").fetchone()[0]
    assert despues == antes


def test_numero_de_retencion_no_puede_duplicarse(con, datos):
    # el índice único (esquema.sql) es la garantía de fondo contra dos
    # numeraciones simultáneas emitiendo el mismo comprobante — numerar()
    # reintenta con el siguiente número si la choca (ver _next_numero_ret)
    import sqlite3
    retenciones.registrar(con, "PRACTICADA", datos["prov"], "2026-02-15",
                          ret_iva=90_000, numero="001-001-9999999")
    ids2 = retenciones.registrar(con, "PRACTICADA", datos["prov"], "2026-02-16", ret_iva=50_000)
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("UPDATE retencion SET numero = ? WHERE id = ?",
                   ("001-001-9999999", ids2[0]))


def test_no_anular_retencion_de_un_pago(con, datos):
    doc = facturas.obtener(con, 1)["documento_id"]
    cartera.aplicar(con, doc, 11_000_000, "2026-02-10", "banco", retencion_iva=300_000)
    rid = retenciones.listar(con)[0]["id"]
    with pytest.raises(retenciones.ErrorRetencion):
        retenciones.anular(con, rid)


def test_retencion_no_supera_importe(con, datos):
    doc = facturas.obtener(con, 1)["documento_id"]
    with pytest.raises(cartera.ErrorCartera):
        cartera.aplicar(con, doc, 11_000_000, "2026-02-10", "banco",
                        retencion_iva=11_000_000)


def test_marangatu_descuenta_retencion_sufrida(con, datos):
    doc = facturas.obtener(con, 2)["documento_id"]
    cartera.aplicar(con, doc, 5_500_000, "2026-02-12", "banco", retencion_iva=150_000)
    f = marangatu.formulario_120(con, "2026-02")
    assert f["retenciones_iva_sufridas"] == 150_000
    # débito 500.000 − crédito 1.000.000 (compra del fixture) − retención sufrida 150.000
    assert f["saldo_a_favor"] == pytest.approx(650_000)


def test_export_libro_retenciones(con, datos):
    from contabilidad import export_excel
    doc = facturas.obtener(con, 1)["documento_id"]
    cartera.aplicar(con, doc, 11_000_000, "2026-02-10", "banco", retencion_iva=300_000)
    data = export_excel.libro_retenciones(con, "2026-02-01", "2026-02-28")
    assert data[:2] == b"PK"


def test_comprobante_retencion(con, datos):
    doc = facturas.obtener(con, 1)["documento_id"]   # compra al proveedor
    cartera.aplicar(con, doc, 11_000_000, "2026-02-10", "banco", retencion_iva=300_000)
    ids = [r["id"] for r in retenciones.listar(con, sentido="PRACTICADA")]
    assert ids
    num = retenciones.numerar(con, ids)
    assert num.startswith("001-001-")

    c = retenciones.comprobante(con, num)
    assert c["retenido"]["nombre"] == "Servicios ACME"
    assert c["iva"]["importe"] == 300_000 and c["total_retenido"] == 300_000
    assert c["origen"]["numero"] == "002-001-0000050"

    html = retenciones.comprobante_html(con, num)
    assert "Comprobante de retención" in html and "300.000" in html and "Servicios ACME" in html

    archivo = retenciones.archivo_marangatu(con, "2026-02", "PRACTICADA")
    assert "|1|80011122|Servicios ACME|" in archivo and "|300000" in archivo


def test_numerar_dos_comprobantes_seguidos(con, datos):
    """Regresión de portabilidad: _next_numero_ret() sacaba los últimos 7
    dígitos con SUBSTR(numero, -7) — en SQLite son "los últimos 7 caracteres",
    pero en PostgreSQL un índice negativo devuelve la cadena ENTERA (no hay
    equivalente de "contar desde el final"), así que el CAST a entero fallaba
    en el segundo comprobante en adelante. El primero nunca lo disparaba
    porque no había ningún 'numero' previo que pasar por SUBSTR."""
    doc = facturas.obtener(con, 1)["documento_id"]   # factura de compra, Gs 11.000.000
    cartera.aplicar(con, doc, 5_000_000, "2026-02-10", "banco", retencion_iva=100_000)
    cartera.aplicar(con, doc, 6_000_000, "2026-02-11", "banco", retencion_iva=100_000)
    ids = sorted(r["id"] for r in retenciones.listar(con, sentido="PRACTICADA"))
    assert len(ids) == 2
    assert retenciones.numerar(con, [ids[0]]) == "001-001-0000001"
    assert retenciones.numerar(con, [ids[1]]) == "001-001-0000002"


def test_registrar_y_anular_con_commit_false_no_comitea(con, datos):
    prov = terceros.crear(con, "PROVEEDOR", "Prov Commit")
    ids = retenciones.registrar(con, "PRACTICADA", prov, "2026-02-10",
                                ret_iva=50_000, base=500_000, commit=False)
    # antes de comitear, nadie más ve la fila (misma conexión igual la ve: en
    # SQLite sin autocommit las lecturas propias sí ven lo no comiteado; lo que
    # importa es que rollback() la descarte)
    con.rollback()
    assert con.execute("SELECT 1 FROM retencion WHERE id = ?", (ids[0],)).fetchone() is None

    ids2 = retenciones.registrar(con, "PRACTICADA", prov, "2026-02-10", ret_iva=50_000, base=500_000)
    retenciones.anular(con, ids2[0], commit=False)
    con.rollback()
    assert con.execute("SELECT estado FROM retencion WHERE id = ?",
                       (ids2[0],)).fetchone()["estado"] == "REGISTRADA"   # el rollback deshizo la anulación
