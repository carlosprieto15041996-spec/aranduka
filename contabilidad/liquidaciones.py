"""Vacaciones, liquidación final y liquidación anual de IRP (Paraguay).

Complementa `contabilidad.nomina`. Ver `contabilidad.paraguay` para las reglas
legales (días de vacaciones, preaviso, indemnización, escala IRP).

Advertencia: la liquidación de IRP es una **estimación**. La declaración real
(formulario 515) admite deducciones y reglas que exceden este módulo.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date

from . import asientos, config
from .asientos import Linea
from .db import auditar
from .nomina import obtener_empleado
from .paraguay import (ParametrosPY, anios_indemnizables, dias_vacaciones,
                       irp_impuesto_anual, preaviso_dias)


class ErrorLiquidacion(Exception):
    pass


def _g(con, x: float) -> int:
    return int(round(x, config.get_int(con, "moneda_decimales", 0)))


def _meses_entre(desde: str, hasta: str) -> float:
    d, h = date.fromisoformat(desde), date.fromisoformat(hasta)
    return (h.year - d.year) * 12 + (h.month - d.month) + (h.day - d.day) / 30


# ------------------------------------------------------------ vacaciones
def registrar_vacaciones(con: sqlite3.Connection, empleado_id: int, fecha_desde: str,
                         fecha_hasta: str, fecha_pago: str, *, dias: float | None = None,
                         generar_asiento: bool = True, usuario: str = "sistema") -> int:
    e = obtener_empleado(con, empleado_id)
    if not e["fecha_ingreso"]:
        raise ErrorLiquidacion("El empleado no tiene fecha de ingreso registrada")
    par = ParametrosPY.desde_db(con)
    antig = _meses_entre(e["fecha_ingreso"], fecha_desde)
    dias = dias if dias is not None else dias_vacaciones(antig)
    importe = _g(con, e["salario_base"] / 30 * dias)
    obrero = _g(con, importe * par.ips_obrero) if e["aporta_ips"] else 0
    patronal = _g(con, importe * par.ips_patronal) if e["aporta_ips"] else 0
    liquido = importe - obrero

    asiento_id = None
    if generar_asiento:
        lineas = [Linea("6430", debe=importe), Linea("6420", debe=patronal),
                  Linea("4760", haber=obrero + patronal), Linea("4650", haber=liquido)]
        lineas = [ln for ln in lineas if ln.debe or ln.haber]
        asiento_id = asientos.registrar(
            con, fecha_pago, f"Vacaciones {e['nombre']} ({fecha_desde} a {fecha_hasta})",
            lineas, referencia=f"VAC-{empleado_id}-{fecha_desde}", usuario=usuario)

    cur = con.execute(
        "INSERT INTO vacaciones (empleado_id, fecha_desde, fecha_hasta, fecha_pago, dias, "
        "importe, aporte_obrero, aporte_patronal, liquido, asiento_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (empleado_id, fecha_desde, fecha_hasta, fecha_pago, dias, importe, obrero, patronal,
         liquido, asiento_id),
    )
    auditar(con, "vacaciones", "empleado", empleado_id, f"{dias} días importe={importe}", usuario)
    con.commit()
    return cur.lastrowid


# ------------------------------------------------------------ liquidación final
def calcular_liquidacion(con: sqlite3.Connection, empleado_id: int, fecha_egreso: str,
                         motivo: str, *, con_justa_causa: bool = False,
                         preaviso_otorgado: bool = True, dias_trabajados_mes: float = 30,
                         vacaciones_pendientes_dias: float | None = None,
                         usuario: str = "sistema") -> int:
    """Calcula y registra la liquidación final. motivo: DESPIDO / RENUNCIA / MUTUO / FIN_CONTRATO."""
    e = obtener_empleado(con, empleado_id)
    if not e["fecha_ingreso"]:
        raise ErrorLiquidacion("El empleado no tiene fecha de ingreso registrada")
    par = ParametrosPY.desde_db(con)
    antig = _meses_entre(e["fecha_ingreso"], fecha_egreso)
    sal = e["salario_base"]
    dia = sal / 30
    anio = fecha_egreso[:4]

    meses_en_anio = _meses_entre(f"{anio}-01-01", fecha_egreso)
    meses_periodo_vac = min(antig, _meses_entre(f"{int(anio)-1}-{fecha_egreso[5:]}", fecha_egreso)
                            if antig >= 12 else antig)

    conceptos: dict[str, dict] = {}

    def add(nombre, importe, *, salarial=True, cuenta="6400"):
        conceptos[nombre] = {"importe": _g(con, importe), "salarial": salarial, "cuenta": cuenta}

    add("Salario proporcional", dia * dias_trabajados_mes)
    add("Aguinaldo proporcional", sal * meses_en_anio / 12, cuenta="6410")

    vac_dias = vacaciones_pendientes_dias
    if vac_dias is None:
        vac_dias = dias_vacaciones(antig) * meses_periodo_vac / 12
    add("Vacaciones proporcionales no gozadas", dia * vac_dias, cuenta="6430")

    despido_injustificado = motivo.upper() == "DESPIDO" and not con_justa_causa
    if despido_injustificado:
        add("Indemnización por despido", dia * 15 * anios_indemnizables(antig),
            salarial=False, cuenta="6440")
        if not preaviso_otorgado:
            add("Preaviso omitido", dia * preaviso_dias(antig), salarial=False, cuenta="6440")

    total_haberes = sum(c["importe"] for c in conceptos.values())
    base_ips = sum(c["importe"] for c in conceptos.values() if c["salarial"])
    obrero = _g(con, base_ips * par.ips_obrero) if e["aporta_ips"] else 0
    patronal = _g(con, base_ips * par.ips_patronal) if e["aporta_ips"] else 0
    neto = total_haberes - obrero

    cur = con.execute(
        "INSERT INTO liquidacion (empleado_id, fecha_egreso, motivo, antiguedad_meses, detalle, "
        "total_haberes, aporte_obrero, total_neto) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (empleado_id, fecha_egreso, motivo.upper(), round(antig, 1),
         json.dumps({"conceptos": conceptos, "aporte_patronal": patronal,
                     "base_ips": base_ips}, ensure_ascii=False),
         total_haberes, obrero, neto),
    )
    auditar(con, "liquidacion", "empleado", empleado_id,
            f"{motivo} antig={antig:.1f}m neto={neto}", usuario)
    con.commit()
    return cur.lastrowid


def contabilizar_liquidacion(con: sqlite3.Connection, liquidacion_id: int,
                             fecha: str | None = None, usuario: str = "sistema") -> int:
    liq = con.execute("SELECT * FROM liquidacion WHERE id = ?", (liquidacion_id,)).fetchone()
    if liq is None:
        raise ErrorLiquidacion(f"Liquidación {liquidacion_id} no existe")
    if liq["asiento_id"]:
        raise ErrorLiquidacion("La liquidación ya está contabilizada")
    e = obtener_empleado(con, liq["empleado_id"])
    detalle = json.loads(liq["detalle"])
    fecha = fecha or liq["fecha_egreso"]

    debe: dict[str, float] = {}
    for c in detalle["conceptos"].values():
        debe[c["cuenta"]] = debe.get(c["cuenta"], 0) + c["importe"]
    patronal = detalle["aporte_patronal"]
    if patronal:
        debe["6420"] = debe.get("6420", 0) + patronal
    haber = {"4760": liq["aporte_obrero"] + patronal, "4650": liq["total_neto"]}

    lineas = ([Linea(c, debe=v) for c, v in debe.items() if v] +
              [Linea(c, haber=v) for c, v in haber.items() if v])
    aid = asientos.registrar(con, fecha, f"Liquidación final {e['nombre']} ({liq['motivo']})",
                             lineas, referencia=f"LIQ-{liquidacion_id}", usuario=usuario)
    con.execute("UPDATE liquidacion SET asiento_id = ? WHERE id = ?", (aid, liquidacion_id))
    auditar(con, "contabilizar", "liquidacion", liquidacion_id, f"asiento {aid}", usuario)
    con.commit()
    return aid


def recibo_liquidacion(con: sqlite3.Connection, liquidacion_id: int) -> dict:
    liq = con.execute("SELECT * FROM liquidacion WHERE id = ?", (liquidacion_id,)).fetchone()
    if liq is None:
        raise ErrorLiquidacion(f"Liquidación {liquidacion_id} no existe")
    e = obtener_empleado(con, liq["empleado_id"])
    d = json.loads(liq["detalle"])
    return {"liquidacion": dict(liq), "empleado": dict(e),
            "conceptos": d["conceptos"], "aporte_patronal": d["aporte_patronal"]}


# ------------------------------------------------------------ IRP anual
def liquidacion_irp_anual(con: sqlite3.Connection, empleado_id: int, anio: int, *,
                          gastos_deducibles: float = 0) -> dict:
    """Estimación de la liquidación anual de IRP (rentas del trabajo)."""
    e = obtener_empleado(con, empleado_id)
    filas = con.execute(
        "SELECT l.codigo, l.tipo, SUM(l.importe) AS imp FROM nomina_linea l "
        "JOIN nomina n ON n.id = l.nomina_id "
        "WHERE n.empleado_id = ? AND n.estado != 'ANULADA' AND n.periodo LIKE ? "
        "GROUP BY l.codigo, l.tipo", (empleado_id, f"{anio}-%"),
    ).fetchall()
    renta_bruta = sum(f["imp"] for f in filas if f["tipo"] == "DEVENGO" and f["codigo"] != "BFA")
    aportes_ips = sum(f["imp"] for f in filas if f["codigo"] == "IPS-O")
    retenido = sum(f["imp"] for f in filas if f["codigo"] == "IRP")

    renta_neta = max(0.0, renta_bruta - aportes_ips - gastos_deducibles)
    impuesto = irp_impuesto_anual(renta_neta)
    saldo = round(impuesto - retenido)
    return {
        "empleado": e["nombre"], "anio": anio,
        "renta_bruta_gravada": _g(con, renta_bruta),
        "aportes_ips_deducibles": _g(con, aportes_ips),
        "gastos_deducibles": _g(con, gastos_deducibles),
        "renta_neta": _g(con, renta_neta),
        "impuesto_liquidado": impuesto,
        "retenciones_practicadas": _g(con, retenido),
        "saldo": abs(saldo),
        "resultado": "A PAGAR" if saldo > 0 else ("A FAVOR" if saldo < 0 else "SIN SALDO"),
    }
