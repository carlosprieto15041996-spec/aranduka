import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import conectar, inicializar, cuentas, asientos, bancos
from contabilidad.asientos import Linea
from contabilidad.bancos import ErrorBanco
from contabilidad.plan_base import PLAN_BASE


def _extracto(tmp_path, filas):
    p = tmp_path / "ext.csv"
    p.write_text("fecha;importe;concepto;referencia;saldo\n" + "\n".join(filas), encoding="utf-8")
    return str(p)


def test_importar_deduplica(con, tmp_path):
    cb = bancos.crear_cuenta_bancaria(con, "Banco", "5720")
    csv1 = _extracto(tmp_path, ["2026-01-02;1000,00;ABONO;R1;1000,00",
                                "2026-01-03;-50,00;CARGO;R2;950,00"])
    r1 = bancos.importar_extracto_csv(con, cb, csv1)
    assert r1 == {"importados": 2, "duplicados": 0, "total": 2}
    r2 = bancos.importar_extracto_csv(con, cb, csv1)
    assert r2["importados"] == 0 and r2["duplicados"] == 2


def _extracto_ofx(tmp_path, transacciones):
    cuerpo = "\n".join(
        f"<STMTTRN>\n<TRNTYPE>{tipo}\n<DTPOSTED>{fecha}120000\n<TRNAMT>{importe}\n"
        f"<FITID>{fitid}\n<NAME>{concepto}\n</STMTTRN>"
        for tipo, fecha, importe, fitid, concepto in transacciones)
    p = tmp_path / "ext.ofx"
    p.write_text(
        "OFXHEADER:100\nDATA:OFXSGML\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS>"
        f"<BANKTRANLIST>{cuerpo}</BANKTRANLIST>"
        "</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>", encoding="utf-8")
    return str(p)


def test_importar_ofx_deduplica_por_fitid(con, tmp_path):
    cb = bancos.crear_cuenta_bancaria(con, "Banco", "5720")
    ofx = _extracto_ofx(tmp_path, [
        ("CREDIT", "20260102", "1000.00", "FIT-1", "ABONO"),
        ("DEBIT", "20260103", "-50.00", "FIT-2", "CARGO"),
    ])
    r1 = bancos.importar_extracto_ofx(con, cb, ofx)
    assert r1 == {"importados": 2, "duplicados": 0, "total": 2}
    movs = con.execute("SELECT fecha, importe, referencia FROM movimiento_banco "
                       "ORDER BY fecha").fetchall()
    assert movs[0]["fecha"] == "2026-01-02" and movs[0]["importe"] == 1000.0
    assert movs[0]["referencia"] == "FIT-1"

    r2 = bancos.importar_extracto_ofx(con, cb, ofx)   # reimport del mismo archivo
    assert r2["importados"] == 0 and r2["duplicados"] == 2


def test_importar_ofx_sin_transacciones_rechaza(con, tmp_path):
    cb = bancos.crear_cuenta_bancaria(con, "Banco", "5720")
    p = tmp_path / "vacio.ofx"
    p.write_text("<OFX></OFX>", encoding="utf-8")
    with pytest.raises(ErrorBanco):
        bancos.importar_extracto_ofx(con, cb, str(p))


def test_conciliacion_automatica_1a1(con, tmp_path):
    cb = bancos.crear_cuenta_bancaria(con, "Banco", "5720")
    asientos.registrar(con, "2026-01-02", "Capital", [
        Linea("5720", debe=10000), Linea("1000", haber=10000)])
    asientos.registrar(con, "2026-01-05", "Compra contado", [
        Linea("6280", debe=200), Linea("5720", haber=200)])
    csv = _extracto(tmp_path, ["2026-01-02;10000,00;APORTACION;R1;10000,00",
                               "2026-01-06;-200,00;SUMINISTRO;R2;9800,00"])
    bancos.importar_extracto_csv(con, cb, csv)
    res = bancos.conciliar_automatico(con, cb, dias=4)
    assert len(res["conciliados"]) == 2
    assert con.execute("SELECT COUNT(*) FROM movimiento_banco WHERE estado='PENDIENTE'").fetchone()[0] == 0


def test_ambiguo_no_se_concilia(con, tmp_path):
    cb = bancos.crear_cuenta_bancaria(con, "Banco", "5720")
    asientos.registrar(con, "2026-01-02", "Venta A", [
        Linea("5720", debe=100), Linea("7050", haber=100)])
    asientos.registrar(con, "2026-01-03", "Venta B", [
        Linea("5720", debe=100), Linea("7050", haber=100)])
    csv = _extracto(tmp_path, ["2026-01-02;100,00;COBRO;R1;100,00"])
    bancos.importar_extracto_csv(con, cb, csv)
    res = bancos.conciliar_automatico(con, cb, dias=4)
    assert res["conciliados"] == [] and len(res["ambiguos"]) == 1


def test_conciliar_manual_valida_importe(con, tmp_path):
    cb = bancos.crear_cuenta_bancaria(con, "Banco", "5720")
    aid = asientos.registrar(con, "2026-01-02", "Capital", [
        Linea("5720", debe=10000), Linea("1000", haber=10000)])
    mov = con.execute("SELECT id FROM movimiento WHERE asiento_id=? AND cuenta='5720'", (aid,)).fetchone()["id"]
    csv = _extracto(tmp_path, ["2026-01-02;9999,00;APORTACION;R1;9999,00"])
    bancos.importar_extracto_csv(con, cb, csv)
    mb = con.execute("SELECT id FROM movimiento_banco").fetchone()["id"]
    with pytest.raises(ErrorBanco):
        bancos.conciliar_manual(con, mb, mov)


def test_regla_genera_asiento_y_concilia(con, tmp_path):
    cb = bancos.crear_cuenta_bancaria(con, "Banco", "5720")
    bancos.crear_regla(con, "COMISION", "6290", signo="-")
    csv = _extracto(tmp_path, ["2026-01-31;-12,00;COMISION MANTENIMIENTO;R1;-12,00"])
    bancos.importar_extracto_csv(con, cb, csv)
    res = bancos.aplicar_reglas(con, cb)
    assert len(res) == 1
    a = asientos.obtener(con, res[0]["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["6290"] == (12.0, 0.0)
    assert movs["5720"] == (0.0, 12.0)
    assert con.execute("SELECT estado FROM movimiento_banco").fetchone()[0] == "CONCILIADO"


def test_estado_conciliacion_y_deshacer(con, tmp_path):
    cb = bancos.crear_cuenta_bancaria(con, "Banco", "5720")
    bancos.crear_regla(con, "re:COMIS|INTERES", "6290", signo="-")
    asientos.registrar(con, "2026-01-02", "Capital", [
        Linea("5720", debe=10000), Linea("1000", haber=10000)])
    csv = _extracto(tmp_path, ["2026-01-02;10000,00;APORTACION;R1;10000,00",
                               "2026-01-31;-12,00;COMISIONES;R2;9988,00"])
    bancos.importar_extracto_csv(con, cb, csv)
    bancos.conciliar_automatico(con, cb)
    bancos.aplicar_reglas(con, cb)
    e = bancos.estado_conciliacion(con, cb)
    assert e["conciliado"] and e["diferencia"] == 0.0 and e["saldo_banco"] == 9988.0

    mb_com = con.execute("SELECT id FROM movimiento_banco WHERE importe=-12").fetchone()["id"]
    bancos.deshacer_conciliacion(con, mb_com)
    assert con.execute("SELECT estado FROM movimiento_banco WHERE id=?", (mb_com,)).fetchone()[0] == "PENDIENTE"
    # el asiento de la regla queda anulado -> saldo contable vuelve a 10000
    e2 = bancos.estado_conciliacion(con, cb)
    assert e2["saldo_contable"] == 10000.0


def test_columnas_cargo_abono(con, tmp_path):
    cb = bancos.crear_cuenta_bancaria(con, "Banco", "5720")
    p = tmp_path / "ext.csv"
    p.write_text("fecha;cargo;abono;concepto\n2026-01-02;;1000,00;ABONO\n2026-01-03;50,00;;CARGO\n",
                 encoding="utf-8")
    bancos.importar_extracto_csv(con, cb, str(p), col_cargo="cargo", col_abono="abono")
    imps = sorted(r["importe"] for r in con.execute("SELECT importe FROM movimiento_banco"))
    assert imps == [-50.0, 1000.0]
