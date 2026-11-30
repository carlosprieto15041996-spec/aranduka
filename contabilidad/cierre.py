"""Cierre contable del ejercicio.

    regularizar()      lleva ingresos y gastos del año a la cuenta 1290 (Resultado del ejercicio)
    cerrar_ejercicio() traspasa 1290 -> 1200 (Resultados acumulados) y marca el ejercicio cerrado
    reabrir_ejercicio() vuelve a abrirlo (acción administrativa)

Las cuentas de balance (activo/pasivo/patrimonio) no se saldan: los informes son
acumulados, así que los saldos se arrastran solos al ejercicio siguiente.
"""
from __future__ import annotations

import sqlite3

from . import asientos, reportes
from .asientos import Linea
from .db import auditar

CUENTA_RESULTADO_EJERCICIO = "1290"
CUENTA_RESULTADOS_ACUMULADOS = "1200"


class ErrorCierre(Exception):
    pass


def _ejercicio(con, anio):
    e = con.execute("SELECT * FROM ejercicio WHERE anio = ?", (anio,)).fetchone()
    if e is None:
        raise ErrorCierre(f"No existe el ejercicio {anio}")
    return e


def _tiene_asiento(con, referencia) -> bool:
    return con.execute("SELECT 1 FROM asiento WHERE referencia = ? AND anulado = 0",
                       (referencia,)).fetchone() is not None


def _prerequisitos_cierre(con, anio: int) -> list[str]:
    """Chequeos que un cierre mecánico (traspasar saldos) no puede detectar por
    sí solo: activos fijos sin depreciar hasta diciembre del año que se quiere
    cerrar. Cerrar sin esto deja el resultado del ejercicio sistemáticamente
    inflado (falta el gasto de depreciación de esos meses)."""
    problemas = []
    fin = f"{anio}-12-31"
    for a in con.execute(
            "SELECT id, nombre, vida_util_meses FROM activo_fijo "
            "WHERE estado = 'ALTA' AND fecha_alta <= ?", (fin,)).fetchall():
        meses_dep = con.execute(
            "SELECT COUNT(*) AS n FROM depreciacion WHERE activo_fijo_id = ?",
            (a["id"],)).fetchone()["n"]
        if meses_dep >= a["vida_util_meses"]:
            continue   # ya depreciado por completo, no queda nada pendiente
        if not con.execute(
                "SELECT 1 FROM depreciacion WHERE activo_fijo_id = ? AND periodo = ?",
                (a["id"], f"{anio}-12")).fetchone():
            problemas.append(
                f"El activo '{a['nombre']}' no tiene corrida la depreciación de diciembre de {anio}")
    return problemas


def estado_cierre(con: sqlite3.Connection, anio: int) -> dict:
    e = _ejercicio(con, anio)
    ini, fin = f"{anio}-01-01", f"{anio}-12-31"
    er = reportes.estado_resultados(con, ini, fin, sin_regularizacion=True)
    return {
        "anio": anio,
        "cerrado": bool(e["cerrado"]),
        "regularizado": _tiene_asiento(con, f"REGULARIZACION-{anio}"),
        "traspasado": _tiene_asiento(con, f"CIERRE-{anio}"),
        "resultado": er["resultado"],
        "total_ingresos": er["total_ingresos"],
        "total_gastos": er["total_gastos"],
        "prerequisitos_pendientes": _prerequisitos_cierre(con, anio),
    }


def regularizar(con: sqlite3.Connection, anio: int, fecha: str | None = None,
                usuario: str = "sistema") -> int:
    e = _ejercicio(con, anio)
    if e["cerrado"]:
        raise ErrorCierre("El ejercicio está cerrado")
    ref = f"REGULARIZACION-{anio}"
    if _tiene_asiento(con, ref):
        raise ErrorCierre(f"El ejercicio {anio} ya fue regularizado")
    fecha = fecha or f"{anio}-12-31"
    ini, fin = f"{anio}-01-01", f"{anio}-12-31"

    filas = con.execute(
        "SELECT m.cuenta, c.naturaleza, SUM(m.debe - m.haber) AS neto "
        "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
        "JOIN cuenta c ON c.codigo = m.cuenta "
        "WHERE a.anulado = 0 AND a.fecha BETWEEN ? AND ? AND c.naturaleza IN ('INGRESO','GASTO') "
        "GROUP BY m.cuenta, c.naturaleza HAVING ABS(SUM(m.debe - m.haber)) > 0.005 ORDER BY m.cuenta",
        (ini, fin),
    ).fetchall()
    if not filas:
        raise ErrorCierre("No hay ingresos ni gastos que regularizar")

    lineas: list[Linea] = []
    resultado = 0.0
    for f in filas:
        neto = round(f["neto"], 2)
        if f["naturaleza"] == "INGRESO":
            # saldo acreedor -> se salda al debe
            lineas.append(Linea(f["cuenta"], debe=-neto))
            resultado += -neto
        else:
            # saldo deudor -> se salda al haber
            lineas.append(Linea(f["cuenta"], haber=neto))
            resultado -= neto
    resultado = round(resultado, 2)
    if resultado >= 0:
        lineas.append(Linea(CUENTA_RESULTADO_EJERCICIO, haber=resultado))
    else:
        lineas.append(Linea(CUENTA_RESULTADO_EJERCICIO, debe=-resultado))

    aid = asientos.registrar(con, fecha, f"Regularización de resultados {anio}",
                             lineas, referencia=ref, usuario=usuario)
    auditar(con, "regularizar", "ejercicio", anio, f"resultado={resultado} asiento={aid}", usuario)
    con.commit()
    return aid


def cerrar_ejercicio(con: sqlite3.Connection, anio: int, fecha: str | None = None, *,
                     forzar: bool = False, usuario: str = "sistema") -> dict:
    e = _ejercicio(con, anio)
    if e["cerrado"]:
        raise ErrorCierre("El ejercicio ya está cerrado")
    if not _tiene_asiento(con, f"REGULARIZACION-{anio}"):
        raise ErrorCierre("Primero hay que regularizar el ejercicio")
    if not forzar:
        pendientes = _prerequisitos_cierre(con, anio)
        if pendientes:
            raise ErrorCierre(
                "Hay activos fijos sin depreciar del año " + str(anio) + ": " +
                "; ".join(pendientes) +
                ". Corré la depreciación de los meses que falten, o pasá forzar=True "
                "si es intencional.")
    fecha = fecha or f"{anio}-12-31"

    saldo = con.execute(
        "SELECT COALESCE(SUM(m.debe - m.haber), 0) AS s FROM movimiento m "
        "JOIN asiento a ON a.id = m.asiento_id "
        "WHERE a.anulado = 0 AND m.cuenta = ? AND a.fecha BETWEEN ? AND ?",
        (CUENTA_RESULTADO_EJERCICIO, f"{anio}-01-01", f"{anio}-12-31"),
    ).fetchone()["s"]
    saldo = round(saldo, 2)   # <0 = beneficio (saldo acreedor), >0 = pérdida

    aid = None
    try:
        if abs(saldo) > 0.005:
            if saldo < 0:   # beneficio: 1290 al debe, 1200 al haber
                lineas = [Linea(CUENTA_RESULTADO_EJERCICIO, debe=-saldo),
                          Linea(CUENTA_RESULTADOS_ACUMULADOS, haber=-saldo)]
            else:           # pérdida
                lineas = [Linea(CUENTA_RESULTADOS_ACUMULADOS, debe=saldo),
                          Linea(CUENTA_RESULTADO_EJERCICIO, haber=saldo)]
            aid = asientos.registrar(con, fecha,
                                     f"Traspaso del resultado del ejercicio {anio} a resultados acumulados",
                                     lineas, referencia=f"CIERRE-{anio}", usuario=usuario,
                                     commit=False)

        con.execute("UPDATE ejercicio SET cerrado = 1 WHERE anio = ?", (anio,))
        auditar(con, "cerrar", "ejercicio", anio, f"resultado={-saldo} asiento={aid}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"anio": anio, "resultado": round(-saldo, 2), "asiento_traspaso": aid, "cerrado": True}


def reabrir_ejercicio(con: sqlite3.Connection, anio: int, *, forzar: bool = False,
                      usuario: str = "sistema") -> None:
    _ejercicio(con, anio)
    if not forzar:
        siguiente = con.execute("SELECT cerrado FROM ejercicio WHERE anio = ?", (anio + 1,)).fetchone()
        depende = (siguiente is not None and siguiente["cerrado"]) or _tiene_asiento(
            con, f"REGULARIZACION-{anio + 1}")
        if depende:
            raise ErrorCierre(
                f"El ejercicio {anio + 1} ya fue regularizado o cerrado y sus saldos parten de "
                f"los de {anio}: reabrí primero {anio + 1} (o pasá forzar=True si sabés lo que hacés).")
    con.execute("UPDATE ejercicio SET cerrado = 0 WHERE anio = ?", (anio,))
    auditar(con, "reabrir", "ejercicio", anio, None, usuario)
    con.commit()
