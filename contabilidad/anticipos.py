"""Anticipos del impuesto a la renta (IRE / IRP) a cuenta del ejercicio.

El contribuyente paga N cuotas (por defecto 4) durante el año. Al liquidar el
impuesto anual, los anticipos pagados se descuentan del saldo.

Base de cálculo:
  · **IRE** (RG 123/2022, cierres 31/12 desde el ejercicio 2023): el 25 % del
    **promedio del IRE de los últimos 3 ejercicios** (los años sin declaración
    cuentan como 0). Si ese promedio no supera Gs 10.000.000 no hay obligación
    de anticipar (`py_anticipo_ire_exento_hasta`).
  · **IRP**: el 25 % del impuesto del ejercicio anterior.

Los meses de vencimiento y los porcentajes son parametrizables (config
`py_anticipo_*`); el calendario real lo fija la DNIT por resolución.
"""
from __future__ import annotations

import calendar
import sqlite3
from datetime import date

from . import asientos, config
from .asientos import Linea
from .db import auditar


class ErrorAnticipo(Exception):
    pass


def _ire_del_anio(con, anio: int) -> float:
    from . import liquidaciones
    try:
        return float(liquidaciones.liquidacion_ire(con, anio)["impuesto_liquidado"])
    except Exception:
        return 0.0


def _base_anticipo(con, tipo: str, anio: int) -> float:
    """Impuesto base para calcular las cuotas del año `anio`."""
    from . import liquidaciones
    if tipo == "IRE":
        # RG 123/2022: promedio del IRE de los 3 ejercicios anteriores
        # (los años sin declaración = 0).
        promedio = sum(_ire_del_anio(con, anio - k) for k in (1, 2, 3)) / 3
        exento_hasta = config.get_float(con, "py_anticipo_ire_exento_hasta", 10_000_000)
        return 0.0 if promedio <= exento_hasta else promedio
    try:
        return float(liquidaciones.liquidacion_irp_contribuyente(con, anio - 1)["impuesto_total"])
    except Exception:
        return 0.0


def _vencimientos(con, anio: int, cuotas: int) -> list[str]:
    meses = [int(m) for m in str(config.get(con, "py_anticipo_meses", "5,7,9,11")).split(",") if m.strip()]
    while len(meses) < cuotas:
        meses.append(min(12, (meses[-1] if meses else 0) + 2))
    out = []
    for m in meses[:cuotas]:
        d = min(15, calendar.monthrange(anio, m)[1])
        out.append(date(anio, m, d).isoformat())
    return out


def plan(con: sqlite3.Connection, anio: int, tipo: str = "IRE", *,
         impuesto_anterior: float | None = None, usuario: str = "sistema") -> list[dict]:
    """Calcula (y registra si no existen) las cuotas de anticipo del año."""
    tipo = tipo.upper()
    if tipo not in ("IRE", "IRP"):
        raise ErrorAnticipo("tipo debe ser IRE o IRP")
    cuotas = config.get_int(con, "py_anticipo_cuotas", 4)
    pct = config.get_float(con, "py_anticipo_pct", 0.25)
    base = impuesto_anterior if impuesto_anterior is not None else _base_anticipo(con, tipo, anio)
    monto_cuota = int(round(base * pct))
    vtos = _vencimientos(con, anio, cuotas)

    existentes = {r["numero"]: r for r in con.execute(
        "SELECT * FROM anticipo WHERE tipo = ? AND anio = ?", (tipo, anio))}
    for n in range(1, cuotas + 1):
        if n in existentes:
            if not existentes[n]["pagado"]:
                con.execute("UPDATE anticipo SET monto = ?, vencimiento = ? WHERE id = ?",
                            (monto_cuota, vtos[n - 1], existentes[n]["id"]))
        else:
            con.execute(
                "INSERT INTO anticipo (tipo, anio, numero, monto, vencimiento) VALUES (?, ?, ?, ?, ?)",
                (tipo, anio, n, monto_cuota, vtos[n - 1]))
    auditar(con, "planificar", "anticipo", f"{tipo}-{anio}",
            f"{cuotas} x {monto_cuota}", usuario)
    con.commit()
    return listar(con, anio, tipo)


def mora(con: sqlite3.Connection, anio: int, tipo: str | None = None,
        a_fecha: str | None = None) -> dict:
    """Recargo estimado de las cuotas vencidas y sin pagar (Ley 125/1991 art. 171):

    - interés moratorio: 1,5% mensual, día por día (Decreto 10.768/2013;
      configurable en `mora_tasa_mensual`);
    - multa por mora escalonada según los meses de atraso: 4%, 6%, 8%, 10% y
      12% desde el 5º mes (`mora_multa_escala`, separada por comas).

    Es una estimación: el monto exacto lo liquida Marangatú al generar la boleta.
    """
    a_fecha = a_fecha or date.today().isoformat()
    tasa_mensual = config.get_float(con, "mora_tasa_mensual", 0.015)
    escala = [float(x) for x in str(config.get(con, "mora_multa_escala", "0.04,0.06,0.08,0.10,0.12")
                                    ).split(",") if x.strip()]
    filas = []
    total_recargo = total_multa = 0.0
    for a in listar(con, anio, tipo):
        if a["pagado"] or a["vencimiento"] >= a_fecha:
            continue
        dias = (date.fromisoformat(a_fecha) - date.fromisoformat(a["vencimiento"])).days
        recargo = round(a["monto"] * tasa_mensual * dias / 30, 2)
        meses = -(-dias // 30)                          # mes de atraso iniciado cuenta entero
        multa = round(a["monto"] * escala[min(meses, len(escala)) - 1], 2) if escala else 0.0
        total_recargo += recargo
        total_multa += multa
        filas.append({**a, "dias_atraso": dias, "recargo": recargo, "multa": multa})
    return {"anio": anio, "a_fecha": a_fecha, "tasa_mensual": tasa_mensual,
            "cuotas_vencidas": filas, "total_recargo": round(total_recargo, 2),
            "total_multa": round(total_multa, 2),
            "total_a_pagar_extra": round(total_recargo + total_multa, 2)}


def listar(con: sqlite3.Connection, anio: int, tipo: str | None = None) -> list[dict]:
    sql = "SELECT * FROM anticipo WHERE anio = ?"
    p: list = [anio]
    if tipo:
        sql += " AND tipo = ?"
        p.append(tipo.upper())
    sql += " ORDER BY tipo, numero"
    return [{**dict(r), "pagado": bool(r["pagado"])} for r in con.execute(sql, p)]


def pagados_del_anio(con: sqlite3.Connection, anio: int, tipo: str) -> float:
    r = con.execute(
        "SELECT COALESCE(SUM(monto), 0) AS s FROM anticipo WHERE anio = ? AND tipo = ? AND pagado = 1",
        (anio, tipo.upper())).fetchone()
    return float(r["s"])


def pagar(con: sqlite3.Connection, anticipo_id: int, fecha: str, *,
          cuenta_tesoreria: str = "5720", generar_asiento: bool = True,
          usuario: str = "sistema") -> dict:
    a = con.execute("SELECT * FROM anticipo WHERE id = ?", (anticipo_id,)).fetchone()
    if a is None:
        raise ErrorAnticipo("El anticipo no existe")
    if a["pagado"]:
        raise ErrorAnticipo("El anticipo ya está pagado")
    asiento_id = None
    try:
        if generar_asiento:
            cta = config.get(con, "py_anticipo_cuenta", "1360")
            asiento_id = asientos.registrar(
                con, fecha, f"Anticipo {a['tipo']} {a['anio']} · cuota {a['numero']}/"
                f"{config.get_int(con, 'py_anticipo_cuotas', 4)}",
                [Linea(cta, debe=a["monto"]), Linea(cuenta_tesoreria, haber=a["monto"])],
                referencia=f"ANT-{a['tipo']}-{a['anio']}-{a['numero']}", usuario=usuario,
                commit=False)
        con.execute("UPDATE anticipo SET pagado = 1, fecha_pago = ?, asiento_id = ? WHERE id = ?",
                    (fecha, asiento_id, anticipo_id))
        auditar(con, "pagar", "anticipo", anticipo_id, f"{a['monto']} en {fecha}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {**dict(con.execute("SELECT * FROM anticipo WHERE id = ?", (anticipo_id,)).fetchone()),
            "pagado": True}
