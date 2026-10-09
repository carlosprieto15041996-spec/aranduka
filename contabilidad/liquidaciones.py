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
    # el aguinaldo no lleva aporte IPS (igual que en nomina.calcular_aguinaldo);
    # `salarial` acá solo decide la base del IPS
    add("Aguinaldo proporcional", sal * meses_en_anio / 12, salarial=False, cuenta="6410")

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


def _anticipos_pagados(con, anio: int, impuesto: str) -> float:
    from . import anticipos as _ant
    return _ant.pagados_del_anio(con, anio, impuesto)


def _retenciones_renta_sufridas(con, d: str, h: str) -> float:
    from . import retenciones as _ret
    return sum(f["importe"] for f in _ret.listar(con, sentido="SUFRIDA", desde=d, hasta=h)
               if f["tipo"] == "RENTA" and f["estado"] == "REGISTRADA")


def _credito(leer, que: str, avisos: list[str]) -> float:
    """Lee un crédito fiscal (anticipos, retenciones). Si falla, lo toma como 0
    pero lo AVISA: antes quedaba en 0 en silencio y el saldo a pagar salía inflado."""
    try:
        return leer()
    except Exception as e:  # noqa: BLE001
        avisos.append(f"No se pudieron leer {que} ({e}); se tomaron como 0. "
                      f"Revisalos y cargalos a mano antes de presentar.")
        return 0.0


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
    er = reportes.estado_resultados(con, d, h, sin_regularizacion=True)
    if ingresos_trabajo is None:
        ingresos_trabajo = er["total_ingresos"]
    if gastos_deducibles is None:
        gastos_deducibles = er["total_gastos"]
    avisos: list[str] = []
    if anticipos is None:
        anticipos = _credito(lambda: _anticipos_pagados(con, anio, "IRP"),
                             "los anticipos pagados", avisos)
    if retenciones_sufridas is None:
        retenciones_sufridas = _credito(lambda: _retenciones_renta_sufridas(con, d, h),
                                        "las retenciones de renta sufridas", avisos)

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
        "avisos": avisos,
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
_IRE_ANIOS_ARRASTRE = 5   # art. 18 Ley 6380/2019: pérdidas compensables hasta 5 años


def _perdidas_disponibles(con, anio: int) -> list[dict]:
    """Filas confirmadas con saldo de pérdida propia sin consumir, dentro de
    la ventana de 5 años (art. 18 Ley 6380/2019), de la más vieja a la más
    nueva -- se consumen en ese orden porque son las que antes vencen."""
    return [dict(r) for r in con.execute(
        "SELECT anio, perdida_trasladable FROM ire_liquidacion "
        "WHERE anio BETWEEN ? AND ? AND perdida_trasladable > 0.005 ORDER BY anio",
        (anio - _IRE_ANIOS_ARRASTRE, anio - 1))]


def _perdidas_arrastrables(con, anio: int) -> float:
    """Pérdidas fiscales trasladables de ejercicios anteriores todavía dentro
    de la ventana de 5 años (casilla 96 del F.500). La porción que "superó
    los 5 años" (casilla 98) no hace falta calcularla aparte: un ejercicio
    fuera de este rango simplemente no entra en la suma."""
    return round(sum(f["perdida_trasladable"] for f in _perdidas_disponibles(con, anio)), 2)


def liquidacion_ire(con: sqlite3.Connection, anio: int, *,
                    ajustes_no_deducibles: float = 0.0, ingresos_no_gravados: float = 0.0,
                    anticipos: float | None = None, retenciones_sufridas: float | None = None,
                    percepciones: float = 0.0, saldo_favor_anterior: float = 0.0,
                    regimen: str = "ire_general") -> dict:
    """Liquidación anual del IRE para un cliente **persona jurídica**, con
    referencia a las casillas del Formulario N° 500 (Instructivo IRE General
    versión 3, DNIT) para el caso GENERAL de una PyME — quedan fuera de
    alcance (no se calculan) los regímenes especiales que ese mismo
    formulario contempla aparte: usuarios de Zona Franca, Maquila, renta
    presunta por forestación/inmuebles (art. 19), precios de transferencia y
    beneficios fiscales especiales (Rubros 2, 3, 6 y 7 del formulario).

    Los "gastos/ingresos no deducibles" del régimen general (casillas 40-74)
    son docenas de categorías legales específicas que este sistema no
    desglosa una por una; `ajustes_no_deducibles` sigue siendo un ajuste
    agregado que carga el contador (equivalente a la sumatoria de esas
    casillas), no una estimación automática.
    """
    from . import config, reportes
    d, h = f"{anio}-01-01", f"{anio}-12-31"
    er = reportes.estado_resultados(con, d, h, sin_regularizacion=True)
    resultado_contable = er["resultado"]

    avisos: list[str] = []
    if anticipos is None:
        anticipos = _credito(lambda: _anticipos_pagados(con, anio, "IRE"),
                             "los anticipos pagados", avisos)
    if retenciones_sufridas is None:
        retenciones_sufridas = _credito(lambda: _retenciones_renta_sufridas(con, d, h),
                                        "las retenciones de renta sufridas", avisos)

    tasa = config.get_float(con, "py_ire_tasa", 0.10)
    umbral_simple = config.get_float(con, "py_ire_simple_umbral", 2_000_000_000)
    if regimen == "ire_simple":
        # IRE SIMPLE: renta neta = la MENOR entre (ingresos − egresos) y el 30 % de los ingresos
        # -- régimen sin compensación de pérdidas de ejercicios anteriores.
        por_diferencia = er["total_ingresos"] - er["total_gastos"]
        por_presuncion = er["total_ingresos"] * 0.30
        renta_neta = round(min(por_diferencia, por_presuncion), 2)
        utilidad_fiscal = max(0.0, renta_neta)
        perdida_fiscal = max(0.0, -renta_neta)
        perdida_arrastrable_anterior = perdida_compensada = perdida_trasladable = 0.0
        formulario = "501"
    else:
        # casilla 92/94: Resultado Fiscal del Ejercicio (Pérdida/Utilidad)
        resultado_fiscal = round(resultado_contable + (ajustes_no_deducibles or 0)
                                 - (ingresos_no_gravados or 0), 2)
        utilidad_fiscal = max(0.0, resultado_fiscal)          # casilla 94
        perdida_fiscal = max(0.0, -resultado_fiscal)          # casilla 92 (=casilla 95 en Rubro 5)
        perdida_arrastrable_anterior = _perdidas_arrastrables(con, anio)   # casilla 96
        perdida_total = round(perdida_fiscal + perdida_arrastrable_anterior, 2)   # casilla 97/99
        # casilla 100: lo compensable no puede superar el 20% de la utilidad fiscal
        perdida_compensada = round(min(perdida_total, utilidad_fiscal * 0.20), 2)
        perdida_trasladable = round(max(0.0, perdida_total - perdida_compensada), 2)  # casilla 101
        renta_neta = round(utilidad_fiscal - perdida_compensada, 2)    # casilla 103
        formulario = "500"

    impuesto = _g(con, renta_neta * tasa) if renta_neta > 0 else 0   # casilla 116/120

    creditos = round((anticipos or 0) + (retenciones_sufridas or 0)
                     + (percepciones or 0) + (saldo_favor_anterior or 0), 2)  # casilla 114
    saldo = round(impuesto - creditos)   # casilla 115 (a favor) / 123 (a pagar)

    return {
        "anio": anio,
        "avisos": avisos,
        "contribuyente": config.get(con, "fe_razon_social", ""),
        "ruc": config.get(con, "fe_ruc", ""),
        "regimen": regimen,
        "formulario": formulario,
        "tasa": tasa,
        "ingresos": _g(con, er["total_ingresos"]),
        "gastos": _g(con, er["total_gastos"]),
        "resultado_contable": _g(con, resultado_contable),
        "ajustes_no_deducibles": _g(con, ajustes_no_deducibles or 0),
        "ingresos_no_gravados": _g(con, ingresos_no_gravados or 0),
        "utilidad_fiscal": _g(con, utilidad_fiscal),               # casilla 94
        "perdida_fiscal_ejercicio": _g(con, perdida_fiscal),       # casilla 92
        "perdida_arrastrable_anterior": _g(con, perdida_arrastrable_anterior),  # casilla 96
        "perdida_compensada": _g(con, perdida_compensada),         # casilla 100
        "perdida_trasladable": _g(con, perdida_trasladable),       # casilla 101
        "renta_neta_imponible": _g(con, renta_neta),               # casilla 103
        "impuesto_liquidado": impuesto,                            # casilla 120
        "creditos": {
            "anticipos": _g(con, anticipos or 0),
            "retenciones_sufridas": _g(con, retenciones_sufridas or 0),
            "percepciones": _g(con, percepciones or 0),
            "saldo_favor_anterior": _g(con, saldo_favor_anterior or 0),
            "total": _g(con, creditos),
        },
        "saldo": abs(saldo),
        "resultado": "A PAGAR" if saldo > 0 else ("A FAVOR" if saldo < 0 else "SIN IMPUESTO"),
        "supera_umbral_simple": er["total_ingresos"] > umbral_simple,
        "umbral_simple": _g(con, umbral_simple),
        "confirmado": con.execute("SELECT 1 FROM ire_liquidacion WHERE anio = ?",
                                  (anio,)).fetchone() is not None,
    }


def confirmar_ire(con: sqlite3.Connection, anio: int, *, usuario: str = "sistema", **kwargs) -> dict:
    """Persiste la liquidación del año (recalculada con los mismos criterios
    que liquidacion_ire(), pasados en `kwargs`) para que su pérdida propia (si
    la hay) esté disponible al liquidar los próximos ejercicios (hasta 5 años,
    art. 18 Ley 6380/2019). Sin esto, la compensación de pérdidas no tiene de
    dónde arrastrar.

    La fila de CADA año guarda solo la pérdida que ESE año generó por cuenta
    propia (perdida_fiscal_ejercicio); lo que un año compensa lo consume de
    las filas de ORIGEN (las más viejas primero, porque son las que antes
    vencen), no arma un pool agregado en la fila del año que compensa -- así
    no se cuenta dos veces el mismo remanente cuando un tercer año mira hacia
    atrás y sumaría ambas filas.
    """
    r = liquidacion_ire(con, anio, **kwargs)
    if r["regimen"] != "ire_general":
        raise ErrorLiquidacion("Solo se confirma/arrastra pérdida en el régimen IRE general")
    try:
        restante = r["perdida_compensada"]
        for fila in _perdidas_disponibles(con, anio):
            if restante <= 0.005:
                break
            usar = min(restante, fila["perdida_trasladable"])
            con.execute("UPDATE ire_liquidacion SET perdida_trasladable = ? WHERE anio = ?",
                       (round(fila["perdida_trasladable"] - usar, 2), fila["anio"]))
            restante = round(restante - usar, 2)
        con.execute(
            "INSERT INTO ire_liquidacion (anio, utilidad_fiscal, perdida_fiscal, "
            "perdida_compensada, perdida_trasladable, renta_neta, impuesto_liquidado) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(anio) DO UPDATE SET utilidad_fiscal=excluded.utilidad_fiscal, "
            "perdida_fiscal=excluded.perdida_fiscal, perdida_compensada=excluded.perdida_compensada, "
            "perdida_trasladable=excluded.perdida_trasladable, renta_neta=excluded.renta_neta, "
            "impuesto_liquidado=excluded.impuesto_liquidado, confirmado_en=datetime('now')",
            (anio, r["utilidad_fiscal"], r["perdida_fiscal_ejercicio"], r["perdida_compensada"],
             r["perdida_fiscal_ejercicio"], r["renta_neta_imponible"], r["impuesto_liquidado"]),
        )
        auditar(con, "confirmar", "ire_liquidacion", anio,
               f"renta_neta={r['renta_neta_imponible']} impuesto={r['impuesto_liquidado']}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {**r, "confirmado": True}


def reabrir_ire(con: sqlite3.Connection, anio: int, *, forzar: bool = False,
                usuario: str = "sistema") -> None:
    if not con.execute("SELECT 1 FROM ire_liquidacion WHERE anio = ?", (anio,)).fetchone():
        raise ErrorLiquidacion(f"El IRE {anio} no está confirmado")
    if not forzar:
        # un ejercicio posterior ya confirmado pudo haber arrastrado la
        # perdida_trasladable de este año (art. 18, ventana de 5 años); si se
        # reabre y se recalcula distinto, ese arrastre queda desactualizado
        posteriores = con.execute(
            "SELECT anio FROM ire_liquidacion WHERE anio BETWEEN ? AND ? ORDER BY anio",
            (anio + 1, anio + _IRE_ANIOS_ARRASTRE)).fetchall()
        if posteriores:
            anios = ", ".join(str(p["anio"]) for p in posteriores)
            raise ErrorLiquidacion(
                f"Los ejercicios {anios} ya están confirmados y pueden haber arrastrado la "
                f"pérdida de {anio}; reabrilos primero (del más reciente al más viejo), o "
                "pasá forzar=True si sabés lo que hacés.")
    con.execute("DELETE FROM ire_liquidacion WHERE anio = ?", (anio,))
    auditar(con, "reabrir", "ire_liquidacion", anio, None, usuario)
    con.commit()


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
    for r in reportes._saldos_por_naturaleza(con, ("INGRESO", "GASTO"), d, h, True):
        item = {"cuenta": r["cuenta"], "nombre": r["nombre"],
                "importe": _g(con, abs(r["neto"]))}
        (ingresos if r["naturaleza"] == "INGRESO" else egresos).append(item)
    return {
        **liq,
        "detalle_ingresos": ingresos,
        "detalle_egresos": egresos,
        "familiares": familiares_cargo(con),
    }
