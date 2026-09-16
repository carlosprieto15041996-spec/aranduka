"""Legislación laboral y fiscal de Paraguay aplicada a la nómina.

Referencias: Código del Trabajo (Ley 213/93 y modif.), Ley 98/92 y modif. (IPS),
Ley 6380/2019 (Impuesto a la Renta Personal - IRP).

Los valores legales (salario mínimo, tasas) se leen de `parametro` y pueden
actualizarse por decreto/ley sin tocar el código.

Advertencia: la retención de IRP aquí es una **estimación mensual simplificada**
(anualiza la renta gravada del mes y aplica la escala progresiva / 12). La
liquidación real del IRP es anual y admite deducciones; consúltese a un
profesional. Por defecto la retención de IRP está desactivada por empleado.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import config

# IRP - rentas del trabajo: escala progresiva sobre la renta neta ANUAL (Ley 6380/2019)
#   8%  hasta ₲ 50.000.000
#   9%  de ₲ 50.000.001 a ₲ 150.000.000
#   10% desde ₲ 150.000.001
IRP_TRAMOS = [(50_000_000, 0.08), (150_000_000, 0.09), (float("inf"), 0.10)]

# Recargos sobre el valor hora ordinario
RECARGO_EXTRA_DIURNA = 0.50    # +50%
RECARGO_EXTRA_NOCTURNA = 1.00  # +100%
RECARGO_FERIADO = 1.00         # +100% (día feriado / descanso)

# Bonificación familiar: 5% del salario mínimo por hijo (art. 261 CT)
BONIF_FAMILIAR_PORC_SMN = 0.05


@dataclass
class ParametrosPY:
    salario_minimo: float
    ips_obrero: float
    ips_patronal: float
    jornada_mensual_horas: int

    @classmethod
    def desde_db(cls, con) -> "ParametrosPY":
        return cls(
            salario_minimo=config.get_float(con, "py_salario_minimo", 2_798_309),
            ips_obrero=config.get_float(con, "py_ips_obrero", 0.09),
            ips_patronal=config.get_float(con, "py_ips_patronal", 0.165),
            jornada_mensual_horas=config.get_int(con, "py_jornada_mensual_horas", 208),
        )


@dataclass
class Novedades:
    """Novedades del mes para un empleado."""
    dias_trabajados: float = 30
    horas_extra_diurnas: float = 0
    horas_extra_nocturnas: float = 0
    horas_feriado: float = 0
    comisiones: float = 0
    gratificaciones: float = 0
    otros_devengos: float = 0
    anticipos: float = 0          # anticipos a descontar (se recuperan contra 4390)
    otras_deducciones: float = 0  # embargos, cuota sindical, etc.


@dataclass
class Empleado:
    salario_base: float
    hijos: int = 0
    aporta_ips: bool = True
    regimen_irp: bool = False


def _g(x: float) -> int:
    """Redondeo a guaraníes enteros."""
    return int(round(x))


def dias_vacaciones(meses_antiguedad: float) -> int:
    """Días hábiles de vacaciones según antigüedad (art. 218 Código del Trabajo)."""
    anios = meses_antiguedad / 12
    if anios < 5:
        return 12
    if anios < 10:
        return 18
    return 30


def preaviso_dias(meses_antiguedad: float) -> int:
    """Días de preaviso según antigüedad (art. 87 Código del Trabajo)."""
    if meses_antiguedad < 1:
        return 0
    if meses_antiguedad <= 12:
        return 30
    anios = meses_antiguedad / 12
    if anios <= 5:
        return 45
    if anios <= 10:
        return 60
    return 90


def anios_indemnizables(meses_antiguedad: float) -> int:
    """Años para la indemnización (art. 91): fracción > 6 meses cuenta como año entero."""
    anios = int(meses_antiguedad // 12)
    if meses_antiguedad % 12 > 6:
        anios += 1
    return anios


def irp_impuesto_anual(renta_neta_anual: float) -> int:
    impuesto = 0.0
    previo = 0.0
    for tope, tasa in IRP_TRAMOS:
        if renta_neta_anual <= previo:
            break
        tramo = min(renta_neta_anual, tope) - previo
        impuesto += tramo * tasa
        previo = tope
    return _g(impuesto)


def irp_retencion_mensual(renta_gravada_mes: float) -> int:
    """Estimación: anualiza, aplica escala progresiva y divide entre 12."""
    return _g(irp_impuesto_anual(renta_gravada_mes * 12) / 12)


def calcular_nomina(emp: Empleado, nov: Novedades, par: ParametrosPY) -> dict:
    """Devuelve el detalle de la nómina mensual: líneas + totales.

    Cada línea: dict(codigo, concepto, tipo, base, cantidad, importe, cuenta, imponible_ips).
    """
    lineas: list[dict] = []

    def add(codigo, concepto, tipo, importe, *, base=None, cantidad=None,
            cuenta=None, imponible_ips=False):
        lineas.append({"codigo": codigo, "concepto": concepto, "tipo": tipo,
                       "base": base, "cantidad": cantidad, "importe": _g(importe),
                       "cuenta": cuenta, "imponible_ips": int(imponible_ips)})

    # ---- DEVENGOS ----
    salario_prop = emp.salario_base * (nov.dias_trabajados / 30)
    add("SAL", "Salario básico", "DEVENGO", salario_prop,
        base=emp.salario_base, cantidad=round(nov.dias_trabajados, 2),
        cuenta="6400", imponible_ips=True)

    valor_hora = emp.salario_base / par.jornada_mensual_horas
    if nov.horas_extra_diurnas:
        add("HED", "Horas extra diurnas (+50%)", "DEVENGO",
            nov.horas_extra_diurnas * valor_hora * (1 + RECARGO_EXTRA_DIURNA),
            cantidad=nov.horas_extra_diurnas, cuenta="6400", imponible_ips=True)
    if nov.horas_extra_nocturnas:
        add("HEN", "Horas extra nocturnas (+100%)", "DEVENGO",
            nov.horas_extra_nocturnas * valor_hora * (1 + RECARGO_EXTRA_NOCTURNA),
            cantidad=nov.horas_extra_nocturnas, cuenta="6400", imponible_ips=True)
    if nov.horas_feriado:
        add("FER", "Horas feriado / descanso (+100%)", "DEVENGO",
            nov.horas_feriado * valor_hora * (1 + RECARGO_FERIADO),
            cantidad=nov.horas_feriado, cuenta="6400", imponible_ips=True)
    if nov.comisiones:
        add("COM", "Comisiones", "DEVENGO", nov.comisiones, cuenta="6400", imponible_ips=True)
    if nov.gratificaciones:
        add("GRA", "Gratificaciones", "DEVENGO", nov.gratificaciones, cuenta="6400", imponible_ips=True)
    if nov.otros_devengos:
        add("OTD", "Otros devengos", "DEVENGO", nov.otros_devengos, cuenta="6400", imponible_ips=True)

    if emp.hijos:
        bonif = emp.hijos * par.salario_minimo * BONIF_FAMILIAR_PORC_SMN
        add("BFA", f"Bonificación familiar ({emp.hijos} hijo/s)", "DEVENGO", bonif,
            cantidad=emp.hijos, cuenta="6400", imponible_ips=False)

    total_devengado = sum(l["importe"] for l in lineas if l["tipo"] == "DEVENGO")
    base_ips = sum(l["importe"] for l in lineas if l["tipo"] == "DEVENGO" and l["imponible_ips"])

    # ---- DEDUCCIONES ----
    aporte_obrero = _g(base_ips * par.ips_obrero) if emp.aporta_ips else 0
    if aporte_obrero:
        add("IPS-O", f"Aporte IPS obrero ({par.ips_obrero*100:g}%)", "DEDUCCION",
            aporte_obrero, base=base_ips, cuenta="4760")

    irp = 0
    if emp.regimen_irp:
        # la bonificación familiar (BFA) está exenta de IRP — igual que ya lo
        # trata liquidaciones.liquidacion_irp_anual(); antes se incluía acá
        # (usando total_devengado, que sí la suma) y se sobre-retenía todo el
        # año a cualquier empleado con hijos, corrigiéndose recién al cierre
        renta_gravada = sum(l["importe"] for l in lineas
                            if l["tipo"] == "DEVENGO" and l["codigo"] != "BFA") - aporte_obrero
        irp = irp_retencion_mensual(renta_gravada)
        if irp:
            add("IRP", "Retención IRP (estimación mensual)", "DEDUCCION", irp,
                base=renta_gravada, cuenta="4751")

    if nov.anticipos:
        add("ANT", "Anticipos", "DEDUCCION", nov.anticipos, cuenta="4390")
    if nov.otras_deducciones:
        add("ODE", "Otras deducciones", "DEDUCCION", nov.otras_deducciones, cuenta="4650")

    total_deducciones = sum(l["importe"] for l in lineas if l["tipo"] == "DEDUCCION")

    # ---- APORTE PATRONAL ----
    aporte_patronal = _g(base_ips * par.ips_patronal) if emp.aporta_ips else 0
    if aporte_patronal:
        add("IPS-P", f"Aporte IPS patronal ({par.ips_patronal*100:g}%)", "APORTE_PATRONAL",
            aporte_patronal, base=base_ips, cuenta="6420")

    liquido = total_devengado - total_deducciones

    return {
        "lineas": lineas,
        "total_devengado": total_devengado,
        "base_ips": base_ips,
        "total_deducciones": total_deducciones,
        "aporte_obrero": aporte_obrero,
        "aporte_patronal": aporte_patronal,
        "irp": irp,
        "liquido": liquido,
    }
