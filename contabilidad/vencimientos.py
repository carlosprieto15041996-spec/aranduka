"""Calendario de vencimientos del estudio: qué obligación de qué cliente vence
cuándo, y en qué estado está (presentada / pagada).

Reemplaza el modelo "solo IVA" de `estudio.py`. Todo el estado vive en la base
de **control** (tabla `presentacion`); el catálogo de obligaciones es código
(como `estudio.CHECKLIST_ITEMS` o `seguridad.ROLES`), así que agregar o cambiar
una obligación no pide migración.

**Aviso importante.** Varias reglas de este catálogo todavía no están
confirmadas por un contador matriculado ni por la RG vigente — van marcadas con
`dudoso=True`. Esas obligaciones se muestran en la grilla con el mes pero sin
día exacto, y NO disparan avisos de urgencia alta. Ver el bloque RIESGOS al
final y [[aranduka-fiscal]].
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from . import config, feriados

# ---------------------------------------------------------------- días por RUC
# Calendario perpetuo de la SET (RG 38/2020): día de presentación del mes
# siguiente según la ÚLTIMA cifra del RUC. Se toma el último carácter-dígito del
# string tal cual (la ficha del cliente ya guarda el RUC sin DV).
DIA_PERPETUO = {0: 7, 1: 9, 2: 11, 3: 13, 4: 15, 5: 17, 6: 19, 7: 21, 8: 23, 9: 25}

# Calendario de las DJ informativas (registro de comprobantes, EEFF): perpetuo + 1.
# Confirmado con la tabla "Calendario de Vencimientos DJI" del portal DNIT
# (Vencimiento Ley 6380/19, RG 38/2020): 0→8, 1→10 … 9→26.
DIA_DJI = {d: min(DIA_PERPETUO[d] + 1, 28) for d in range(10)}

# Actualización anual del RUC (RG 79/2021): mes por última cifra. 5, 6, 9 y 1
# salen de las notas de los calendarios mensuales DNIT (may-25, jun-25, set-24,
# nov-25); 2 y 3 no están confirmados. El resto queda sin fecha.
MES_ACT_RUC = {3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8, 9: 9, 0: 10, 1: 11, 2: 12}
# ^ tabla completa (RG SET 79/2021 art. 10), validada en el Manual Maestro v3
#   del estudio (docs/manual_maestro_2026.md, A12).

# IPS: el aporte obrero-patronal vence según la zona / código de planilla del
# número patronal (Res. C.A. IPS 018-001/2020; Manual Maestro v3, A10).
def dia_ips(zona) -> int | None:
    """Día de vencimiento del IPS para la zona patronal; None si no se cargó."""
    z = str(zona or "").strip().lower()
    if not z:
        return None
    if z.startswith(("dom", "serv")):            # seguro doméstico
        return 10
    if z in ("01", "02", "agro"):                # códigos 01/02 (agro)
        return 14
    try:
        n = int(z)
    except ValueError:
        return None
    if n in (1, 2):
        return 11
    if n in (3, 4, 5):
        return 20
    if n in (6, 7, 8):
        return 17
    if 51 <= n <= 9999:
        return 14
    return None

# alias de compatibilidad — estudio.py lo re-exporta
VENCIMIENTO_SET = DIA_PERPETUO


def ultimo_digito(ruc: str | int | None) -> int | None:
    if ruc is None:
        return None
    digs = [c for c in str(ruc) if c.isdigit()]
    return int(digs[-1]) if digs else None


def _dia_por_ruc(ruc, tabla=DIA_PERPETUO) -> int | None:
    d = ultimo_digito(ruc)
    return None if d is None else tabla[d]


def _acota(anio: int, mes: int, dia: int) -> date:
    return date(anio, mes, min(dia, calendar.monthrange(anio, mes)[1]))


def _sumar_meses(anio: int, mes: int, n: int) -> tuple[int, int]:
    total = (mes - 1) + n
    return anio + total // 12, total % 12 + 1


def _mes_delta(aaaa_mm: str, n: int) -> str:
    a, m = _sumar_meses(int(aaaa_mm[:4]), int(aaaa_mm[5:7]), n)
    return f"{a:04d}-{m:02d}"


# ---------------------------------------------------------------- ficha fiscal
@dataclass(frozen=True)
class FichaFiscal:
    slug: str
    ruc: str | None
    tipo_persona: str
    regimen_iva: str
    regimen_renta: str
    mes_cierre: int
    es_agente_retencion: bool
    es_agente_percepcion: bool
    es_agente_informacion: bool
    tiene_empleados: bool
    exenta_anticipo_ire: bool
    ips_zona: str | None = None


def ficha_fiscal(emp) -> FichaFiscal:
    """Normaliza una fila de `empresa` (dict o Row) a una FichaFiscal."""
    g = emp.get if isinstance(emp, dict) else (lambda k, d=None: emp[k] if k in emp.keys() else d)
    try:
        mc = int(g("mes_cierre") or 12)
    except (TypeError, ValueError):
        mc = 12
    return FichaFiscal(
        slug=g("slug"),
        ruc=g("ruc"),
        tipo_persona=(g("tipo_persona") or "juridica"),
        regimen_iva=(g("regimen_iva") or "general"),
        regimen_renta=(g("regimen_renta") or "ire_general"),
        mes_cierre=mc if 1 <= mc <= 12 else 12,
        es_agente_retencion=bool(g("es_agente_retencion")),
        es_agente_percepcion=bool(g("es_agente_percepcion")),
        es_agente_informacion=bool(g("es_agente_informacion")),
        tiene_empleados=bool(g("tiene_empleados")),
        exenta_anticipo_ire=bool(g("exenta_anticipo_ire")),
        ips_zona=(g("ips_zona") or None),
    )


# ---------------------------------------------------------------- catálogo
@dataclass(frozen=True)
class Obligacion:
    slug: str
    etiqueta: str
    grupo: str                       # IVA | Retenciones | Renta | Laboral | Registros | RUC
    formulario: str
    obligacion_set: str
    periodicidad: str                # mensual | trimestral | anual | eventual
    regla: str                       # perpetuo | dji | dia_fijo_mes | cierre_mas_meses
                                     #  | anticipo_ire | trimestre_perpetuo | mes_por_ruc | timbrado
    aplica: Callable[[FichaFiscal], bool]
    params: dict = field(default_factory=dict)
    requiere_pago: bool = False
    presenta_sin_movimiento: bool = False
    dudoso: bool = False             # regla no confirmada: mes sin día, sin avisos críticos
    abrev: str = ""                  # etiqueta corta para el encabezado de la grilla

    def corto(self) -> str:
        return self.abrev or (f"F{self.formulario}" if self.formulario else self.slug[:8])


CATALOGO: list[Obligacion] = [
    # ---- IVA ----
    Obligacion("iva_f120", "IVA — Formulario 120", "IVA", "120", "211",
               "mensual", "perpetuo", lambda f: f.regimen_iva != "ninguno",
               requiere_pago=True),
    # ---- Registros / DJ informativas ----
    Obligacion("reg_comprobantes_mensual", "Registro mensual de comprobantes", "Registros", "241", "955",
               "mensual", "dji", lambda f: f.es_agente_informacion, abrev="Reg. 955"),
    Obligacion("reg_comprobantes_anual", "Registro anual de comprobantes", "Registros", "241", "956",
               "anual", "cierre_mas_meses", lambda f: f.es_agente_informacion and f.regimen_iva == "ninguno",
               params={"meses": 2, "tabla": "dji"}, abrev="Reg. 956"),
    # ---- Retenciones ----
    Obligacion("ret_iva_f122", "Retención de IVA — Formulario 122", "Retenciones", "122", "221",
               "mensual", "dia_fijo_mes", lambda f: f.es_agente_retencion,
               params={"dia": 7}, requiere_pago=True, presenta_sin_movimiento=True),
    Obligacion("ret_renta_f525", "Retención de Renta — Formulario 525", "Retenciones", "525", "725",
               "mensual", "dia_fijo_mes", lambda f: f.es_agente_retencion,
               params={"dia": 7}, requiere_pago=True, presenta_sin_movimiento=True),
    # El IDU sólo corre el mes en que la SA/SRL distribuye utilidades — no todos
    # los meses de toda persona jurídica. Falta un campo en la ficha ("distribuye
    # utilidades este mes" o similar); hasta entonces no se aplica a nadie
    # automáticamente para no ensuciar la grilla de cada cliente jurídico.
    Obligacion("ret_idu_f526", "Retención de IDU — Formulario 526", "Retenciones", "526", "",
               "mensual", "dia_fijo_mes", lambda f: False,
               params={"dia": 13}, requiere_pago=True),
    # ---- Renta empresarial ----
    Obligacion("anticipo_ire", "Anticipo de IRE", "Renta", "", "",
               "trimestral", "anticipo_ire",
               lambda f: f.regimen_renta == "ire_general" and not f.exenta_anticipo_ire,
               params={"meses_dj": 4}, requiere_pago=True, abrev="Ant. IRE"),
    Obligacion("ire_anual_f500", "DJ anual de IRE — Formulario 500", "Renta", "500", "",
               "anual", "cierre_mas_meses", lambda f: f.regimen_renta == "ire_general",
               params={"meses": 4}, requiere_pago=True),
    # IRE SIMPLE: DJ el 3er mes tras el cierre y anticipos el 1º, 3º, 5º y 7º mes
    # siguientes a ese vencimiento (abr, jun, ago, oct con cierre en dic) —
    # portal DNIT, Vencimiento Ley 6380/19.
    Obligacion("ire_simple_f501", "DJ anual de IRE SIMPLE — Formulario 501", "Renta", "501", "",
               "anual", "cierre_mas_meses", lambda f: f.regimen_renta == "ire_simple",
               params={"meses": 3}, requiere_pago=True),
    Obligacion("anticipo_ire_simple", "Anticipo de IRE SIMPLE", "Renta", "", "",
               "trimestral", "anticipo_ire",
               lambda f: f.regimen_renta == "ire_simple" and not f.exenta_anticipo_ire,
               params={"meses_dj": 3}, requiere_pago=True, abrev="Ant. SIMPLE"),
    Obligacion("resimple_pago", "RESIMPLE — cuota trimestral", "Renta", "", "",
               "trimestral", "trimestre_perpetuo", lambda f: f.regimen_renta == "resimple",
               requiere_pago=True, abrev="RESIMPLE"),
    Obligacion("resimple_f502", "RESIMPLE — DJ anual — Formulario 502", "Renta", "502", "",
               "anual", "cierre_mas_meses", lambda f: f.regimen_renta == "resimple",
               params={"meses": 2}),
    # EEFF: mismo mes que la DJ del IRE pero con el calendario DJI. Solo IRE
    # Régimen General (no IRE SIMPLE) — Manual Maestro v3, A7. La DNIT suele
    # prorrogarlo cada año por RG (p. ej. RG 50/2026): ver `aviso`.
    Obligacion("eeff_948", "Estados financieros — obligación 948", "Renta", "", "948",
               "anual", "cierre_mas_meses",
               lambda f: f.tipo_persona == "juridica" and f.regimen_renta == "ire_general",
               params={"meses": 4, "tabla": "dji",
                       "aviso": "La DNIT suele prorrogar este plazo por RG: revisá la del año."},
               abrev="EEFF 948"),
    # ---- Renta personal ----
    Obligacion("irp_f515", "DJ anual de IRP — Formulario 515", "Renta", "515", "",
               "anual", "cierre_mas_meses", lambda f: f.regimen_renta == "irp",
               params={"meses": 3}, requiere_pago=True),
    Obligacion("irp_capital_f516", "DJ IRP — Ganancias de capital — Formulario 516", "Renta", "516", "",
               "anual", "cierre_mas_meses", lambda f: f.regimen_renta == "irp",
               params={"meses": 3}, requiere_pago=True),
    # ---- Laboral ----
    # (La "nómina de personal ante la DNIT" no existe como obligación periódica:
    #  el personal se informa al MTESS (REOP) y al IPS (REI) — Manual Maestro v3, A9.)
    # IPS: el día depende de la zona / código de planilla del número patronal
    # (Res. C.A. IPS 018-001/2020, Manual Maestro v3 A10). Sin zona cargada en la
    # ficha, se muestra el mes sin día.
    Obligacion("ips_obrero_patronal", "IPS — aporte obrero-patronal", "Laboral", "", "",
               "mensual", "ips_zona", lambda f: f.tiene_empleados,
               requiere_pago=True, presenta_sin_movimiento=True, abrev="IPS"),
    # MTESS (Res. 462/2026): la comunicación mensual de liquidación de salarios
    # se confirma mes a mes (requisito del Certificado Laboral) sin un día fijo
    # publicado -> sigue sin día; el Libro de Información Laboral se consolida
    # hasta el último día hábil de marzo del año siguiente.
    Obligacion("mtess_reop", "MTESS — REOP: comunicación mensual de salarios", "Laboral", "", "",
               "mensual", "dia_fijo_mes", lambda f: f.tiene_empleados,
               params={"dia": 15}, dudoso=True, abrev="MTESS"),
    Obligacion("mtess_libro_anual", "MTESS — Libro de Información Laboral (anual)", "Laboral", "", "",
               "anual", "mes_fijo_anual", lambda f: f.tiene_empleados,
               params={"mes": 3, "ultimo_habil": True}, abrev="MTESS anual"),
    # ---- RUC ----
    Obligacion("ruc_actualizacion", "Actualización anual del RUC", "RUC", "", "",
               "anual", "mes_por_ruc", lambda f: True, abrev="Act. RUC"),
    Obligacion("timbrado", "Vencimiento del timbrado", "RUC", "", "",
               "eventual", "timbrado", lambda f: f.regimen_iva != "ninguno", abrev="Timbrado"),
]
POR_SLUG: dict[str, Obligacion] = {o.slug: o for o in CATALOGO}

# El aviso de estas obligaciones usa un `tipo` retro-compatible (lo consumen los
# 3 tests de avisos/cola, notificaciones.py y la SPA).
_TIPO_AVISO = {"iva_f120": "iva"}


def obligaciones_de(f: FichaFiscal) -> list[Obligacion]:
    return [o for o in CATALOGO if o.aplica(f)]


# ---------------------------------------------------------------- fecha de vto.
def _cuota_de_periodo(periodo: str) -> int:
    """'AAAA-Tk' -> k (1..4)."""
    return int(periodo.split("-T")[1])


def _mes_anticipo_ire(mes_cierre: int, k: int, meses_dj: int = 4) -> int:
    """Mes de la cuota k: el 1º, 3º, 5º y 7º mes después del de la DJ."""
    return ((mes_cierre + meses_dj + 2 * k - 1) % 12) or 12


def _fecha_nominal(o: Obligacion, periodo: str, ruc, mes_cierre: int,
                   ips_zona=None) -> date | None:
    """Fecha de vencimiento ANTES de trasladar al día hábil. None si la regla
    necesita el RUC y no hay, o si es una obligación sin fecha calculable."""
    r = o.regla
    if r == "timbrado":
        return None
    if r in ("perpetuo", "dji"):
        tabla = DIA_PERPETUO if r == "perpetuo" else DIA_DJI
        dia = _dia_por_ruc(ruc, tabla)
        if dia is None:
            return None
        a, m = _sumar_meses(int(periodo[:4]), int(periodo[5:7]), 1 if r == "perpetuo" else 2)
        return _acota(a, m, dia)
    if r == "dia_fijo_mes":
        a, m = _sumar_meses(int(periodo[:4]), int(periodo[5:7]), 1)
        return _acota(a, m, int(o.params.get("dia", 15)))
    if r == "ips_zona":
        dia = dia_ips(ips_zona)
        if dia is None:
            return None
        a, m = _sumar_meses(int(periodo[:4]), int(periodo[5:7]), 1)
        return _acota(a, m, dia)
    if r == "mes_fijo_anual":
        a, m = int(periodo[:4]) + 1, int(o.params.get("mes", 3))
        return _acota(a, m, 31)
    if r == "cierre_mas_meses":
        dia = _dia_por_ruc(ruc, DIA_DJI if o.params.get("tabla") == "dji" else DIA_PERPETUO)
        if dia is None:
            return None
        a, m = _sumar_meses(int(periodo[:4]), mes_cierre, int(o.params.get("meses", 4)))
        return _acota(a, m, dia)
    if r == "anticipo_ire":
        dia = _dia_por_ruc(ruc)
        if dia is None:
            return None
        m = _mes_anticipo_ire(mes_cierre, _cuota_de_periodo(periodo), o.params.get("meses_dj", 4))
        return _acota(int(periodo[:4]), m, dia)
    if r == "trimestre_perpetuo":
        dia = _dia_por_ruc(ruc)
        if dia is None:
            return None
        return _acota(int(periodo[:4]), 3 * _cuota_de_periodo(periodo), dia)
    if r == "mes_por_ruc":
        d = ultimo_digito(ruc)
        m = MES_ACT_RUC.get(d)
        if m is None:
            return None
        return _acota(int(periodo[:4]), m, DIA_PERPETUO[d])
    return None


def vencimiento(obligacion: str, periodo: str, ruc, mes_cierre: int = 12,
                *, con_control=None, ips_zona=None) -> str | None:
    """Fecha ISO 'AAAA-MM-DD' del vencimiento, YA trasladada al primer día hábil
    siguiente (sábados, domingos y feriados nacionales PY). None si no aplica o
    falta el RUC cuando la regla lo necesita."""
    o = POR_SLUG.get(obligacion)
    if o is None:
        return None
    base = _fecha_nominal(o, periodo, ruc, mes_cierre, ips_zona)
    if base is None:
        return None
    if o.params.get("ultimo_habil"):          # "hasta el último día hábil del mes"
        return feriados.dia_habil_anterior(base, con_control).isoformat()
    return feriados.dia_habil_siguiente(base, con_control).isoformat()


# ---------------------------------------------------------------- períodos
def _cuota_anual_en_mes(o: Obligacion, mes_cierre: int, aaaa_mm: str) -> str | None:
    """Para una obligación anual: el año de ejercicio cuya DJ vence en aaaa_mm."""
    grid_a, grid_m = int(aaaa_mm[:4]), int(aaaa_mm[5:7])
    for ejercicio in (grid_a, grid_a - 1):
        a, m = _sumar_meses(ejercicio, mes_cierre, int(o.params.get("meses", 4)))
        if a == grid_a and m == grid_m:
            return str(ejercicio)
    return None


def periodos_en_mes(o: Obligacion, ficha: FichaFiscal, aaaa_mm: str) -> list[str]:
    """Los períodos-de-obligación cuyo vencimiento NOMINAL cae en el mes de grilla."""
    grid_a, grid_m = int(aaaa_mm[:4]), int(aaaa_mm[5:7])
    if o.regla == "mes_por_ruc":
        return [str(grid_a)] if MES_ACT_RUC.get(ultimo_digito(ficha.ruc)) == grid_m else []
    if o.regla == "mes_fijo_anual":
        return [str(grid_a - 1)] if int(o.params.get("mes", 3)) == grid_m else []
    if o.periodicidad == "mensual":
        return [_mes_delta(aaaa_mm, -2 if o.regla == "dji" else -1)]
    if o.periodicidad == "trimestral":
        out = []
        for k in (1, 2, 3, 4):
            m = (_mes_anticipo_ire(ficha.mes_cierre, k, o.params.get("meses_dj", 4))
                 if o.regla == "anticipo_ire" else 3 * k)
            if m == grid_m:
                out.append(f"{grid_a}-T{k}")
        return out
    if o.periodicidad == "anual":
        ej = _cuota_anual_en_mes(o, ficha.mes_cierre, aaaa_mm)
        return [ej] if ej else []
    return []   # eventual


# ---------------------------------------------------------------- semáforo
def semaforo(fila: dict | None, o: Obligacion, vence: str | None, hoy: str,
             dias_aviso: int) -> str:
    if fila and fila["no_aplica"]:
        return "gris"
    presentado = bool(fila and fila.get("presentado"))
    pagado = bool(fila and fila.get("pagado"))
    if presentado and (pagado or not o.requiere_pago):
        return "verde"
    if not vence:
        return "sin_fecha"
    dias = (date.fromisoformat(vence) - date.fromisoformat(hoy)).days
    if presentado:                       # falta el pago
        return "rojo" if dias < 0 else "azul"
    if dias < 0:
        return "rojo"
    if dias <= dias_aviso:
        return "amarillo"
    return "futuro"


# ---------------------------------------------------------------- estado + grilla
def _scope(usuario: str | None, rol: str | None) -> bool:
    """True = filtrar por cartera del usuario. Sin usuario (cron, digest de todo
    el estudio) o rol ADMIN => False (ve todos)."""
    return bool(usuario) and (rol or "ADMIN").upper() != "ADMIN"


def _dias_aviso(con_control, dado: int | None) -> int:
    if dado is not None:
        return dado
    return config.get_int(con_control, "py_venc_dias_aviso", 7)


_CELDA_COLS = ("presentado", "presentado_en", "acuse", "monto_declarado", "pagado",
               "pagado_en", "boleta", "monto_pagado", "no_aplica", "responsable", "nota")


def _celda(o: Obligacion, periodo: str, ficha: FichaFiscal, fila: dict | None,
          hoy: str, dias_aviso: int, con_control=None) -> dict:
    vence = vencimiento(o.slug, periodo, ficha.ruc, ficha.mes_cierre, con_control=con_control,
                         ips_zona=ficha.ips_zona)
    est = semaforo(fila, o, vence, hoy, dias_aviso)
    out = {
        "obligacion": o.slug, "etiqueta": o.etiqueta, "grupo": o.grupo,
        "formulario": o.formulario, "obligacion_set": o.obligacion_set,
        "periodo": periodo, "vence": vence, "estado": est,
        "requiere_pago": o.requiere_pago, "dudoso": o.dudoso,
        "presentado": False, "pagado": False, "no_aplica": False,
        "presentado_en": None, "acuse": None, "monto_declarado": None,
        "pagado_en": None, "boleta": None, "monto_pagado": None,
        "responsable": None, "nota": None,
    }
    if fila is not None:
        for k in ("presentado_en", "acuse", "monto_declarado", "pagado_en",
                  "boleta", "monto_pagado", "responsable", "nota"):
            out[k] = fila[k]
        out["presentado"] = bool(fila["presentado"])
        out["pagado"] = bool(fila["pagado"])
        out["no_aplica"] = bool(fila["no_aplica"])
    return out


def _presentaciones(con_control, slugs, periodos) -> dict:
    """{(slug, obligacion, periodo): fila} para varios clientes de una vez."""
    if not slugs or not periodos:
        return {}
    ms, mp = ",".join("?" for _ in slugs), ",".join("?" for _ in periodos)
    filas = con_control.execute(
        f"SELECT * FROM presentacion WHERE empresa_slug IN ({ms}) AND periodo IN ({mp})",
        (*slugs, *periodos)).fetchall()
    return {(f["empresa_slug"], f["obligacion"], f["periodo"]): dict(f) for f in filas}


def estado_cliente_periodo(con_control, slug: str, ficha: FichaFiscal, aaaa_mm: str,
                           *, hoy: str | None = None, dias_aviso: int | None = None,
                           incluir_anuales: bool = True) -> list[dict]:
    hoy = hoy or date.today().isoformat()
    da = _dias_aviso(con_control, dias_aviso)
    obligs = obligaciones_de(ficha)
    pares: list[tuple[Obligacion, str]] = []
    for o in obligs:
        if o.periodicidad == "anual" and not incluir_anuales:
            continue
        for periodo in periodos_en_mes(o, ficha, aaaa_mm):
            pares.append((o, periodo))
    pres = _presentaciones(con_control, [slug], [p for _, p in pares])
    return [_celda(o, periodo, ficha, pres.get((slug, o.slug, periodo)), hoy, da, con_control)
            for o, periodo in pares]


def marcar(con_control, slug: str, obligacion: str, periodo: str, cambios: dict,
           *, usuario: str = "sistema", hoy: str | None = None) -> dict:
    """Upsert del estado de una obligación (presentado / pagado / no aplica / nota)."""
    hoy = hoy or date.today().isoformat()
    from . import empresas as _emp
    from .db import auditar
    if obligacion not in POR_SLUG:
        raise ValueError(f"obligación desconocida: {obligacion}")
    emp = _emp.obtener(con_control, slug)
    if emp is None:
        raise ValueError("la empresa no existe")
    ficha = ficha_fiscal(emp)
    vence = vencimiento(obligacion, periodo, ficha.ruc, ficha.mes_cierre, con_control=con_control,
                         ips_zona=ficha.ips_zona)

    campos = {k: cambios[k] for k in _CELDA_COLS if k in cambios}
    for flag, sello in (("presentado", "presentado_en"), ("pagado", "pagado_en")):
        if campos.get(flag) and sello not in campos:
            campos[sello] = hoy
    for flag in ("presentado", "pagado", "no_aplica"):
        if flag in campos:
            campos[flag] = int(bool(campos[flag]))

    cols = ["empresa_slug", "obligacion", "periodo", "vence", "actualizado_en",
            "actualizado_por", *campos]
    vals = [slug, obligacion, periodo, vence, hoy, usuario,
            *campos.values()]
    sets = ", ".join(f"{c}=excluded.{c}" for c in ("vence", "actualizado_en",
                     "actualizado_por", *campos))
    marc = ", ".join("?" for _ in cols)
    con_control.execute(
        f"INSERT INTO presentacion ({', '.join(cols)}) VALUES ({marc}) "
        f"ON CONFLICT(empresa_slug, obligacion, periodo) DO UPDATE SET {sets}",
        vals)
    auditar(con_control, "presentacion", "presentacion", f"{slug}/{obligacion}/{periodo}",
            ", ".join(f"{k}={v}" for k, v in campos.items()) or "sin cambios", usuario)
    con_control.commit()

    fila = con_control.execute(
        "SELECT * FROM presentacion WHERE empresa_slug=? AND obligacion=? AND periodo=?",
        (slug, obligacion, periodo)).fetchone()
    da = _dias_aviso(con_control, None)
    return _celda(POR_SLUG[obligacion], periodo, ficha, dict(fila) if fila else None,
                  hoy, da, con_control)


def calendario(con_control, periodo: str | None = None, *, usuario: str | None = None,
               rol: str | None = None, incluir_anuales: bool = False,
               hoy: str | None = None) -> dict:
    """Grilla clientes × obligaciones del mes, con semáforo. NO abre la base de
    cada cliente: todo sale de la base de control."""
    from . import empresas as _emp
    hoy = hoy or date.today().isoformat()
    periodo = periodo or hoy[:7]
    da = _dias_aviso(con_control, None)
    clientes_raw = [e for e in _emp.listar(con_control, usuario=usuario,
                                           solo_asignadas=_scope(usuario, rol)) if e.get("activa")]

    fichas = {e["slug"]: ficha_fiscal(e) for e in clientes_raw}
    # pares (cliente, obligación, período) a resolver
    plan: dict[str, list[tuple[Obligacion, str]]] = {}
    periodos_todos: set[str] = set()
    cols_orden: list[str] = []
    cols_vistas: dict[str, Obligacion] = {}
    for e in clientes_raw:
        f = fichas[e["slug"]]
        pares = []
        for o in obligaciones_de(f):
            if o.periodicidad == "anual" and not incluir_anuales:
                continue
            for per in periodos_en_mes(o, f, periodo):
                pares.append((o, per))
                periodos_todos.add(per)
                if o.slug not in cols_vistas:
                    cols_vistas[o.slug] = o
                    cols_orden.append(o.slug)
        plan[e["slug"]] = pares

    pres = _presentaciones(con_control, list(plan), list(periodos_todos))
    equipos = {e["slug"]: e.get("encargado") for e in clientes_raw}

    clientes = []
    pend = venc = 0
    por_oblig: dict[str, dict] = {s: {"total": 0, "presentadas": 0, "vencidas": 0} for s in cols_orden}
    for e in clientes_raw:
        celdas = {}
        for o, per in plan[e["slug"]]:
            c = _celda(o, per, fichas[e["slug"]], pres.get((e["slug"], o.slug, per)), hoy, da, con_control)
            celdas[o.slug] = c
            po = por_oblig[o.slug]
            po["total"] += 1
            if c["estado"] == "verde":
                po["presentadas"] += 1
            elif c["estado"] == "rojo":
                po["vencidas"] += 1
                venc += 1
            if c["estado"] in ("amarillo", "rojo", "futuro", "azul", "sin_fecha"):
                pend += 1
        clientes.append({
            "slug": e["slug"], "nombre": e["nombre"], "ruc": e.get("ruc"), "dv": e.get("dv"),
            "regimen_iva": e.get("regimen_iva"), "regimen_renta": e.get("regimen_renta"),
            "encargado": equipos.get(e["slug"]), "celdas": celdas,
        })

    return {
        "periodo": periodo, "hoy": hoy, "dias_aviso": da,
        "obligaciones": [{"slug": s, "etiqueta": cols_vistas[s].etiqueta,
                          "corto": cols_vistas[s].corto(),
                          "grupo": cols_vistas[s].grupo, "formulario": cols_vistas[s].formulario,
                          "obligacion_set": cols_vistas[s].obligacion_set,
                          "dudoso": cols_vistas[s].dudoso} for s in cols_orden],
        "clientes": clientes,
        "resumen": {"clientes": len(clientes), "pendientes": pend, "vencidas": venc,
                    "por_obligacion": por_oblig},
    }


def calendario_cliente(con_control, slug: str, anio: int | None = None,
                       *, hoy: str | None = None) -> dict:
    """Matriz de los 12 meses del año × obligaciones activas del cliente.
    El handler ya validó puede_ver()."""
    from . import empresas as _emp
    hoy = hoy or date.today().isoformat()
    anio = anio or int(hoy[:4])
    emp = _emp.obtener(con_control, slug)
    if emp is None:
        raise ValueError("la empresa no existe")
    ficha = ficha_fiscal(emp)
    da = _dias_aviso(con_control, None)
    obligs = obligaciones_de(ficha)

    # plan[obligacion.slug] = [(mes_grilla, periodo)] — se indexa por el MES DE
    # LA GRILLA (no por el mes del `vence` ya trasladado): un vencimiento de fin
    # de mes puede correrse al mes siguiente por un feriado, y bucketearlo por
    # `vence` lo haría desaparecer de la columna (o del año) al que pertenece.
    plan: dict[str, list[tuple[str, str]]] = {o.slug: [] for o in obligs}
    periodos_todos: list[str] = []
    for o in obligs:
        for mes in range(1, 13):
            aaaa_mm = f"{anio:04d}-{mes:02d}"
            for per in periodos_en_mes(o, ficha, aaaa_mm):
                plan[o.slug].append((aaaa_mm, per))
                periodos_todos.append(per)
    pres = _presentaciones(con_control, [slug], periodos_todos)

    filas = []
    for o in obligs:
        celdas: dict[str, list[dict]] = {}
        for aaaa_mm, per in plan[o.slug]:
            c = _celda(o, per, ficha, pres.get((slug, o.slug, per)), hoy, da, con_control)
            celdas.setdefault(aaaa_mm, []).append(c)
        filas.append({"obligacion": o.slug, "etiqueta": o.etiqueta, "grupo": o.grupo,
                      "periodicidad": o.periodicidad, "dudoso": o.dudoso, "celdas": celdas})
    return {"slug": slug, "nombre": emp["nombre"], "anio": anio, "hoy": hoy,
            "ficha": {"regimen_iva": ficha.regimen_iva, "regimen_renta": ficha.regimen_renta,
                      "mes_cierre": ficha.mes_cierre, "tiene_empleados": ficha.tiene_empleados,
                      "es_agente_retencion": ficha.es_agente_retencion},
            "obligaciones": filas}


# ---------------------------------------------------------------- avisos
def _mes_anterior(aaaa_mm: str) -> str:
    return _mes_delta(aaaa_mm, -1)


def avisos(con_control, *, hoy: str | None = None, dias_aviso: int | None = None,
           usuario: str | None = None, rol: str | None = None) -> dict:
    """Digest de vencimientos por vencer / vencidos + honorarios + cierre +
    timbrado. Reemplaza a estudio.avisos(). Sin usuario/rol => todo el estudio
    (lo llama notificaciones.enviar_avisos y estudio.cola_operativa).

    Las obligaciones `dudoso` NO generan aviso (regla no confirmada)."""
    from . import empresas as _emp
    from .db import conectar_empresa, inicializar
    hoy = hoy or date.today().isoformat()
    hoy_d = date.fromisoformat(hoy)
    da = _dias_aviso(con_control, dias_aviso)
    per_actual = hoy[:7]

    clientes = [e for e in _emp.listar(con_control, usuario=usuario,
                                       solo_asignadas=_scope(usuario, rol)) if e.get("activa")]
    out: list[dict] = []

    # --- obligaciones del catálogo (no dudosas) por vencer / vencidas ---
    for e in clientes:
        ficha = ficha_fiscal(e)
        for o in obligaciones_de(ficha):
            if o.dudoso or o.regla == "timbrado":
                continue
            # el período que se declara / vence en este mes calendario
            for per in periodos_en_mes(o, ficha, per_actual):
                v = vencimiento(o.slug, per, ficha.ruc, ficha.mes_cierre, con_control=con_control,
                         ips_zona=ficha.ips_zona)
                if not v:
                    continue
                fila = con_control.execute(
                    "SELECT presentado, no_aplica FROM presentacion "
                    "WHERE empresa_slug=? AND obligacion=? AND periodo=?",
                    (e["slug"], o.slug, per)).fetchone()
                if fila and (fila["presentado"] or fila["no_aplica"]):
                    continue
                dias = (date.fromisoformat(v) - hoy_d).days
                base = _TIPO_AVISO.get(o.slug, o.slug)
                if dias < 0:
                    out.append({"slug": e["slug"], "cliente": e["nombre"],
                                "tipo": f"{base}_vencido", "urgencia": 3, "fecha": v,
                                "texto": f"{o.etiqueta} de {per} VENCIDO ({-dias} día(s))"})
                elif dias <= da:
                    out.append({"slug": e["slug"], "cliente": e["nombre"],
                                "tipo": f"{base}_por_vencer", "urgencia": 2, "fecha": v,
                                "texto": f"{o.etiqueta} de {per} vence en {dias} día(s) ({v})"})

        # --- honorarios (base de control) ---
        h = con_control.execute(
            "SELECT emitido, pagado FROM honorario WHERE empresa_slug=? AND periodo=?",
            (e["slug"], per_actual)).fetchone()
        plan = con_control.execute(
            "SELECT monto FROM honorario_plan WHERE empresa_slug=?", (e["slug"],)).fetchone()
        if plan and plan["monto"] > 0:
            if not h:
                out.append({"slug": e["slug"], "cliente": e["nombre"], "tipo": "honorario_sin_generar",
                            "urgencia": 1, "fecha": None,
                            "texto": f"Honorario de {per_actual} sin generar"})
            elif not h["pagado"]:
                out.append({"slug": e["slug"], "cliente": e["nombre"], "tipo": "honorario_impago",
                            "urgencia": 1, "fecha": None,
                            "texto": f"Honorario de {per_actual} sin cobrar"})

        # --- cierre del ejercicio + timbrado: requieren abrir la base del cliente ---
        try:
            c = conectar_empresa(e["slug"])
            try:
                inicializar(c)
                mc = int(e.get("mes_cierre") or 12)
                if hoy_d.month == (mc % 12) + 1:
                    anio_cierre = hoy_d.year if mc != 12 else hoy_d.year - 1
                    r = c.execute("SELECT cerrado FROM ejercicio WHERE anio=?", (anio_cierre,)).fetchone()
                    if r and not r["cerrado"]:
                        out.append({"slug": e["slug"], "cliente": e["nombre"], "tipo": "cierre_pendiente",
                                    "urgencia": 2, "fecha": None,
                                    "texto": f"Cierre del ejercicio {anio_cierre} pendiente"})
                vto = config.get(c, "fe_timbrado_vence", "")
                if vto:
                    try:
                        d = (date.fromisoformat(vto) - hoy_d).days
                        if d < 0:
                            out.append({"slug": e["slug"], "cliente": e["nombre"], "tipo": "timbrado_vencido",
                                        "urgencia": 3, "fecha": vto, "texto": f"Timbrado VENCIDO el {vto}"})
                        elif d <= 30:
                            out.append({"slug": e["slug"], "cliente": e["nombre"], "tipo": "timbrado_por_vencer",
                                        "urgencia": 2, "fecha": vto,
                                        "texto": f"Timbrado vence en {d} día(s) ({vto})"})
                    except ValueError:
                        pass
            finally:
                c.close()
        except Exception:
            pass

    out.sort(key=lambda a: (-a["urgencia"], a["fecha"] or "9999"))
    return {"hoy": hoy, "total": len(out),
            "criticos": sum(1 for a in out if a["urgencia"] == 3), "avisos": out}


# ---------------------------------------------------------------- utilidades
def catalogo_serializable() -> list[dict]:
    return [{"slug": o.slug, "etiqueta": o.etiqueta, "corto": o.corto(), "grupo": o.grupo,
             "formulario": o.formulario, "obligacion_set": o.obligacion_set,
             "periodicidad": o.periodicidad, "requiere_pago": o.requiere_pago,
             "dudoso": o.dudoso} for o in CATALOGO]


def recalcular(con_control, periodo: str | None = None) -> int:
    """Recomputa `presentacion.vence` (caché) — tras cargar feriados nuevos o
    cambiar el RUC / mes de cierre de un cliente. `periodo=None` => todas."""
    from . import empresas as _emp
    sql = "SELECT id, empresa_slug, obligacion, periodo FROM presentacion"
    args: tuple = ()
    if periodo:
        sql += " WHERE periodo = ?"
        args = (periodo,)
    fichas: dict = {}
    n = 0
    for r in con_control.execute(sql, args).fetchall():
        f = fichas.get(r["empresa_slug"])
        if f is None:
            emp = _emp.obtener(con_control, r["empresa_slug"])
            f = fichas[r["empresa_slug"]] = ficha_fiscal(emp) if emp else False
        if not f:
            continue
        v = vencimiento(r["obligacion"], r["periodo"], f.ruc, f.mes_cierre, con_control=con_control,
                        ips_zona=f.ips_zona)
        con_control.execute("UPDATE presentacion SET vence = ? WHERE id = ?", (v, r["id"]))
        n += 1
    con_control.commit()
    return n


def migrar_tarea_mes_iva(con_control) -> int:
    """One-shot: pasa las filas viejas del checklist (clave='iva', hecho=1) a
    la tabla `presentacion` como iva_f120 presentado."""
    n = 0
    for r in con_control.execute(
            "SELECT empresa_slug, periodo, hecho_en, nota FROM tarea_mes "
            "WHERE clave='iva' AND hecho=1").fetchall():
        try:
            marcar(con_control, r["empresa_slug"], "iva_f120", r["periodo"],
                   {"presentado": True, "presentado_en": r["hecho_en"], "nota": r["nota"]},
                   usuario="migración")
            n += 1
        except ValueError:
            pass
    return n

