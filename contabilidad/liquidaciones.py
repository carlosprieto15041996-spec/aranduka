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


def _hace_un_anio(fecha_iso: str) -> str:
    """Un año antes de `fecha_iso`, sin explotar en 29 de febrero (cae al 28
    si ese año no es bisiesto — `date.replace` no acepta un día inválido)."""
    f = date.fromisoformat(fecha_iso)
    try:
        return f.replace(year=f.year - 1).isoformat()
    except ValueError:
        return f.replace(year=f.year - 1, day=28).isoformat()


# ------------------------------------------------------------ vacaciones
def registrar_vacaciones(con: sqlite3.Connection, empleado_id: int, fecha_desde: str,
                         fecha_hasta: str, fecha_pago: str, *, dias: float | None = None,
                         generar_asiento: bool = True, usuario: str = "sistema") -> int:
    e = obtener_empleado(con, empleado_id)
    if not e["fecha_ingreso"]:
        raise ErrorLiquidacion("El empleado no tiene fecha de ingreso registrada")
    par = ParametrosPY.desde_db(con)
    antig = _meses_entre(e["fecha_ingreso"], fecha_desde)
    if dias is None and antig < 12:
        # Ley del Trabajo art. 218: el derecho a vacaciones anuales recién se
        # adquiere al cumplir un año de servicio — antes esto no se chequeaba
        # y un empleado de 1 mes podía cargarse con los 12 días completos
        raise ErrorLiquidacion(
            f"El empleado todavía no cumplió un año de antigüedad ({antig:.1f} meses) — "
            "no tiene vacaciones devengadas. Si igual corresponde pagar algo "
            "(convenio particular, etc.), pasá `dias` explícito.")
    dias = dias if dias is not None else dias_vacaciones(antig)
    importe = _g(con, e["salario_base"] / 30 * dias)
    obrero = _g(con, importe * par.ips_obrero) if e["aporta_ips"] else 0
    patronal = _g(con, importe * par.ips_patronal) if e["aporta_ips"] else 0
    liquido = importe - obrero

    asiento_id = None
    try:
        if generar_asiento:
            lineas = [Linea("6430", debe=importe), Linea("6420", debe=patronal),
                      Linea("4760", haber=obrero + patronal), Linea("4650", haber=liquido)]
            lineas = [ln for ln in lineas if ln.debe or ln.haber]
            asiento_id = asientos.registrar(
                con, fecha_pago, f"Vacaciones {e['nombre']} ({fecha_desde} a {fecha_hasta})",
                lineas, referencia=f"VAC-{empleado_id}-{fecha_desde}", usuario=usuario,
                commit=False)

        cur = con.execute(
            "INSERT INTO vacaciones (empleado_id, fecha_desde, fecha_hasta, fecha_pago, dias, "
            "importe, aporte_obrero, aporte_patronal, liquido, asiento_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (empleado_id, fecha_desde, fecha_hasta, fecha_pago, dias, importe, obrero, patronal,
             liquido, asiento_id),
        )
        auditar(con, "vacaciones", "empleado", empleado_id, f"{dias} días importe={importe}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return cur.lastrowid


def saldo_vacaciones(con: sqlite3.Connection, empleado_id: int, a_fecha: str | None = None) -> dict:
    """Días de vacaciones devengados según antigüedad (art. 218 CT) menos los
    ya tomados (tabla `vacaciones`) = saldo pendiente. Aproximación, igual que
    el resto de los cálculos de este módulo: el devengo real es discreto (un
    peldaño de días por cada aniversario cumplido, y la escala 12/18/30 sube
    en los aniversarios 5 y 10); acá se suma peldaño por peldaño y se prorratea
    solo el tramo del aniversario en curso."""
    e = obtener_empleado(con, empleado_id)
    if not e["fecha_ingreso"]:
        raise ErrorLiquidacion("El empleado no tiene fecha de ingreso registrada")
    a_fecha = a_fecha or date.today().isoformat()
    antig = _meses_entre(e["fecha_ingreso"], a_fecha)
    if antig < 12:
        return {"empleado_id": empleado_id, "antiguedad_meses": round(antig, 1),
                "dias_devengados": 0.0, "dias_tomados": 0.0, "dias_pendientes": 0.0}
    anios_completos = int(antig // 12)
    devengado = sum(dias_vacaciones(n * 12) for n in range(1, anios_completos + 1))
    meses_tramo_actual = antig - anios_completos * 12
    devengado += dias_vacaciones(antig) * meses_tramo_actual / 12
    tomados = con.execute(
        "SELECT COALESCE(SUM(dias), 0) AS s FROM vacaciones WHERE empleado_id = ?",
        (empleado_id,)).fetchone()["s"]
    return {"empleado_id": empleado_id, "antiguedad_meses": round(antig, 1),
            "dias_devengados": round(devengado, 2), "dias_tomados": round(tomados, 2),
            "dias_pendientes": round(devengado - tomados, 2)}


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

    # el aguinaldo proporcional se cuenta desde el 1/1 del año DE EGRESO, salvo
    # que el empleado haya ingresado después — antes esto no se comparaba con
    # la fecha de ingreso y sobrepagaba mucho a quien entró y salió en el
    # mismo año (p. ej. entra en noviembre, sale en diciembre: cobraba como
    # si hubiera trabajado 11 meses en vez de ~1,6)
    inicio_anio_o_ingreso = max(f"{anio}-01-01", e["fecha_ingreso"])
    meses_en_anio = _meses_entre(inicio_anio_o_ingreso, fecha_egreso)
    meses_periodo_vac = min(antig, _meses_entre(_hace_un_anio(fecha_egreso), fecha_egreso)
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
    try:
        aid = asientos.registrar(con, fecha, f"Liquidación final {e['nombre']} ({liq['motivo']})",
                                 lineas, referencia=f"LIQ-{liquidacion_id}", usuario=usuario,
                                 commit=False)
        con.execute("UPDATE liquidacion SET asiento_id = ? WHERE id = ?", (aid, liquidacion_id))
        auditar(con, "contabilizar", "liquidacion", liquidacion_id, f"asiento {aid}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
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
    # solo las nóminas MENSUALES: el aguinaldo (tipo 'AGUINALDO', periodo
    # 'AAAA-AGUINALDO') está exento de IRP dentro del límite legal y no debe
    # entrar en la renta bruta gravada.
    filas = con.execute(
        "SELECT l.codigo, l.tipo, SUM(l.importe) AS imp FROM nomina_linea l "
        "JOIN nomina n ON n.id = l.nomina_id "
        "WHERE n.empleado_id = ? AND n.estado != 'ANULADA' "
        "AND n.tipo = 'MENSUAL' AND n.periodo LIKE ? "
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


# ------------------------------------------------------------ IRP anual del contribuyente
def liquidacion_irp_contribuyente(
        con: sqlite3.Connection, anio: int, *,
        ingresos_trabajo: float | None = None, ingresos_capital: float = 0.0,
        gastos_deducibles: float | None = None, aporte_ips: float = 0.0,
        anticipos: float | None = None, retenciones_sufridas: float | None = None) -> dict:
    """Liquidación anual de IRP para un cliente **persona física** (formulario 515).

    Si no se pasan los montos, se toman de la contabilidad del cliente:
      · ingresos_trabajo  = ingresos del ejercicio (cuentas de naturaleza INGRESO)
      · gastos_deducibles = gastos del ejercicio (cuentas de naturaleza GASTO)
      · retenciones_sufridas = retenciones de RENTA sufridas en el año

    Es una **estimación**. La DDJJ real admite reglas de deducibilidad (gastos a
    nombre del contribuyente, topes, inversiones) que exceden este cálculo.
    """
    from . import reportes
    d, h = f"{anio}-01-01", f"{anio}-12-31"
    er = reportes.estado_resultados(con, d, h)
    if ingresos_trabajo is None:
        ingresos_trabajo = er["total_ingresos"]
    if gastos_deducibles is None:
        gastos_deducibles = er["total_gastos"]
    if anticipos is None:
        try:
            from . import anticipos as _ant
            anticipos = _ant.pagados_del_anio(con, anio, "IRP")
        except Exception:
            anticipos = 0.0
    if retenciones_sufridas is None:
        try:
            from . import retenciones as _ret
            filas = _ret.listar(con, sentido="SUFRIDA", desde=d, hasta=h)
            retenciones_sufridas = sum(
                f["importe"] for f in filas
                if f["tipo"] == "RENTA" and f["estado"] == "REGISTRADA")
        except Exception:
            retenciones_sufridas = 0.0

    ingresos_total = round(ingresos_trabajo + ingresos_capital, 2)
    ded_total = round(gastos_deducibles + aporte_ips, 2)

    neta_trabajo = max(0.0, round(ingresos_trabajo - gastos_deducibles - aporte_ips, 2))
    neta_capital = max(0.0, round(ingresos_capital, 2))

    imp_trabajo = irp_impuesto_anual(neta_trabajo)
    tasa_cap = config.get_float(con, "py_irp_capital_tasa", 0.08)
    imp_capital = _g(con, neta_capital * tasa_cap)
    impuesto_total = imp_trabajo + imp_capital

    creditos = round((anticipos or 0) + (retenciones_sufridas or 0), 2)
    saldo = round(impuesto_total - creditos)
    umbral = config.get_float(con, "py_irp_umbral", 80_000_000)

    return {
        "anio": anio,
        "contribuyente": config.get(con, "fe_razon_social", ""),
        "ruc": config.get(con, "fe_ruc", ""),
        "es_contribuyente": ingresos_total > umbral,
        "umbral": _g(con, umbral),
        "ingresos": {
            "trabajo": _g(con, ingresos_trabajo),
            "capital": _g(con, ingresos_capital),
            "total": _g(con, ingresos_total),
        },
        "deducciones": {
            "gastos": _g(con, gastos_deducibles),
            "aporte_ips": _g(con, aporte_ips),
            "total": _g(con, ded_total),
        },
        "renta_neta_trabajo": _g(con, neta_trabajo),
        "renta_neta_capital": _g(con, neta_capital),
        "impuesto_trabajo": imp_trabajo,
        "impuesto_capital": imp_capital,
        "impuesto_total": impuesto_total,
        "creditos": {
            "anticipos": _g(con, anticipos or 0),
            "retenciones_sufridas": _g(con, retenciones_sufridas or 0),
            "total": _g(con, creditos),
        },
        "saldo": abs(saldo),
        "resultado": "A PAGAR" if saldo > 0 else ("A FAVOR" if saldo < 0 else "SIN IMPUESTO"),
        "formulario": "515",
    }


# ------------------------------------------------------------ IRE anual (empresas)
def liquidacion_ire(con: sqlite3.Connection, anio: int, *,
                    ajustes_no_deducibles: float = 0.0, ingresos_no_gravados: float = 0.0,
                    anticipos: float | None = None, retenciones_sufridas: float | None = None,
                    regimen: str = "ire_general") -> dict:
    """Liquidación anual del IRE para un cliente **persona jurídica** (formulario 500).

    renta neta imponible = resultado contable antes de impuesto
                           + gastos no deducibles  − ingresos no gravados
    impuesto = renta neta imponible × tasa (10 % general)

    Es una **estimación**. Los ajustes fiscales (no deducibles, límites, provisiones)
    los define el contador; acá se cargan como un total.
    """
    from . import config, reportes
    d, h = f"{anio}-01-01", f"{anio}-12-31"
    er = reportes.estado_resultados(con, d, h)
    resultado_contable = er["resultado"]

    if anticipos is None:
        try:
            from . import anticipos as _ant
            anticipos = _ant.pagados_del_anio(con, anio, "IRE")
        except Exception:
            anticipos = 0.0
    if retenciones_sufridas is None:
        try:
            from . import retenciones as _ret
            filas = _ret.listar(con, sentido="SUFRIDA", desde=d, hasta=h)
            retenciones_sufridas = sum(
                f["importe"] for f in filas
                if f["tipo"] == "RENTA" and f["estado"] == "REGISTRADA")
        except Exception:
            retenciones_sufridas = 0.0

    tasa = config.get_float(con, "py_ire_tasa", 0.10)
    if regimen == "ire_simple":
        # IRE SIMPLE: renta neta = la MENOR entre (ingresos − egresos) y el 30 % de los ingresos
        por_diferencia = er["total_ingresos"] - er["total_gastos"]
        por_presuncion = er["total_ingresos"] * 0.30
        renta_imponible = round(min(por_diferencia, por_presuncion), 2)
        formulario = "501"
    else:
        renta_imponible = round(resultado_contable + (ajustes_no_deducibles or 0)
                                - (ingresos_no_gravados or 0), 2)
        formulario = "500"
    base = max(0.0, renta_imponible)
    impuesto = _g(con, base * tasa)

    creditos = round((anticipos or 0) + (retenciones_sufridas or 0), 2)
    saldo = round(impuesto - creditos)
    umbral_simple = config.get_float(con, "py_ire_simple_umbral", 2_000_000_000)

    return {
        "anio": anio,
        "contribuyente": config.get(con, "fe_razon_social", ""),
        "ruc": config.get(con, "fe_ruc", ""),
        "regimen": regimen,
        "tasa": tasa,
        "ingresos": _g(con, er["total_ingresos"]),
        "gastos": _g(con, er["total_gastos"]),
        "resultado_contable": _g(con, resultado_contable),
        "ajustes_no_deducibles": _g(con, ajustes_no_deducibles or 0),
        "ingresos_no_gravados": _g(con, ingresos_no_gravados or 0),
        "renta_neta_imponible": _g(con, renta_imponible),
        "impuesto_liquidado": impuesto,
        "creditos": {
            "anticipos": _g(con, anticipos or 0),
            "retenciones_sufridas": _g(con, retenciones_sufridas or 0),
            "total": _g(con, creditos),
        },
        "saldo": abs(saldo),
        "resultado": "A PAGAR" if saldo > 0 else ("A FAVOR" if saldo < 0 else "SIN IMPUESTO"),
        "supera_umbral_simple": er["total_ingresos"] > umbral_simple,
        "umbral_simple": _g(con, umbral_simple),
        "formulario": formulario,
    }


# ------------------------------------------------------------ DDJJ informativa IRP (form. 515)
def familiares_cargo(con: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT * FROM familiar_cargo ORDER BY nombre")]


def familiar_agregar(con, nombre, parentesco, *, ci=None, nacimiento=None,
                     desde=None, hasta=None, usuario="sistema") -> dict:
    cur = con.execute(
        "INSERT INTO familiar_cargo (nombre, parentesco, ci, nacimiento, desde, hasta) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (nombre.strip(), parentesco.strip(), ci, nacimiento, desde, hasta))
    auditar(con, "crear", "familiar_cargo", cur.lastrowid, nombre, usuario)
    con.commit()
    return dict(con.execute("SELECT * FROM familiar_cargo WHERE id=?", (cur.lastrowid,)).fetchone())


def familiar_eliminar(con, familiar_id: int, usuario="sistema") -> None:
    con.execute("DELETE FROM familiar_cargo WHERE id=?", (familiar_id,))
    auditar(con, "eliminar", "familiar_cargo", familiar_id, None, usuario)
    con.commit()


def ddjj_irp(con: sqlite3.Connection, anio: int, **over) -> dict:
    """DDJJ informativa del IRP (formulario 515): la liquidación + el detalle de
    ingresos y egresos por cuenta + los familiares a cargo. Sirve de borrador
    para cargar en Aranduka/Marangatú de la DNIT."""
    from . import reportes
    liq = liquidacion_irp_contribuyente(con, anio, **over)
    d, h = f"{anio}-01-01", f"{anio}-12-31"
    ingresos, egresos = [], []
    for r in reportes._saldos_por_naturaleza(con, ("INGRESO", "GASTO"), d, h):
        item = {"cuenta": r["cuenta"], "nombre": r["nombre"],
                "importe": _g(con, abs(r["neto"]))}
        (ingresos if r["naturaleza"] == "INGRESO" else egresos).append(item)
    return {
        **liq,
        "detalle_ingresos": ingresos,
        "detalle_egresos": egresos,
        "familiares": familiares_cargo(con),
    }
