import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import vencimientos as v
from contabilidad import empresas


# ---------------------------------------------------------------- fechas
def test_ultimo_digito_toma_el_string_tal_cual():
    assert v.ultimo_digito("80012345-0") == 0        # con DV: el último char
    assert v.ultimo_digito("80012345") == 5          # sin DV
    assert v.ultimo_digito(None) is None


def test_vencimiento_iva_calendario_perpetuo():
    # RUC term. 0 -> día 7; 7-abr-2026 es martes (hábil)
    assert v.vencimiento("iva_f120", "2026-03", "80012345-0") == "2026-04-07"
    # RUC term. 9 -> día 25; 25-ene-2027 es lunes
    assert v.vencimiento("iva_f120", "2026-12", "1234567-9") == "2027-01-25"
    assert v.vencimiento("iva_f120", "2026-03", None) is None


def test_vencimiento_traslada_al_dia_habil():
    # RUC term. 6 -> día 19; 19-sep-2026 es sábado -> lunes 21
    assert v.vencimiento("iva_f120", "2026-08", "80017726") == "2026-09-21"


def test_vencimiento_retencion_dia_fijo():
    # F122 vence el 7 del mes siguiente, igual para todos los RUC
    assert v.vencimiento("ret_iva_f122", "2026-08", "80012345") == "2026-09-07"
    assert v.vencimiento("ret_renta_f525", "2026-08", "99999999") == "2026-09-07"


def test_vencimiento_ire_anual_cuatro_meses_tras_el_cierre():
    d = v.vencimiento("ire_anual_f500", "2026", "80012345", mes_cierre=12)
    assert d.startswith("2027-04")             # abril del año siguiente


def test_vencimiento_anticipos_ire_por_trimestre():
    meses = [v.vencimiento("anticipo_ire", f"2027-T{k}", "80012345", 12)[5:7] for k in (1, 2, 3, 4)]
    assert meses == ["05", "07", "09", "11"]


def test_vencimiento_obligacion_dudosa_sin_regla_confirmada():
    # ruc_actualizacion: tabla completa (RG 79/2021 art. 10) — term. 0 -> octubre
    assert v.vencimiento("ruc_actualizacion", "2026", "80012340").startswith("2026-10")
    assert v.vencimiento("ruc_actualizacion", "2026", "80012341").startswith("2026-11")
    # la comunicación mensual del MTESS sigue sin día confirmado
    assert v.POR_SLUG["mtess_reop"].dudoso


# ---------------------------------------------------------------- catálogo
def _ficha(**kw):
    base = dict(slug="x", ruc="80012345", tipo_persona="juridica", regimen_iva="general",
               regimen_renta="ire_general", mes_cierre=12, es_agente_retencion=False,
               es_agente_percepcion=False, es_agente_informacion=False,
               tiene_empleados=False, exenta_anticipo_ire=False)
    base.update(kw)
    return v.FichaFiscal(**base)


def test_obligaciones_por_perfil():
    slugs = {o.slug for o in v.obligaciones_de(_ficha())}
    assert "iva_f120" in slugs and "ire_anual_f500" in slugs and "eeff_948" in slugs
    assert "ret_iva_f122" not in slugs and "irp_f515" not in slugs

    ret = {o.slug for o in v.obligaciones_de(_ficha(es_agente_retencion=True, tiene_empleados=True))}
    assert {"ret_iva_f122", "ret_renta_f525", "ips_obrero_patronal", "mtess_reop"} <= ret

    irp = {o.slug for o in v.obligaciones_de(
        _ficha(tipo_persona="fisica", regimen_renta="irp", regimen_iva="ninguno"))}
    assert "irp_f515" in irp and "iva_f120" not in irp and "ire_anual_f500" not in irp


def test_periodos_en_mes():
    fi = _ficha(mes_cierre=12)
    iva = v.POR_SLUG["iva_f120"]
    assert v.periodos_en_mes(iva, fi, "2026-09") == ["2026-08"]      # mensual: mes anterior
    f500 = v.POR_SLUG["ire_anual_f500"]
    assert v.periodos_en_mes(f500, fi, "2027-04") == ["2026"]        # anual: ejercicio que cierra
    assert v.periodos_en_mes(f500, fi, "2027-05") == []
    ant = v.POR_SLUG["anticipo_ire"]
    assert v.periodos_en_mes(ant, fi, "2027-07") == ["2027-T2"]
    # actualización del RUC: sólo en el mes que fija MES_ACT_RUC por dígito
    ractu = v.POR_SLUG["ruc_actualizacion"]
    assert v.periodos_en_mes(ractu, _ficha(ruc="80012341"), "2026-11") == ["2026"]   # dígito 1 -> nov
    assert v.periodos_en_mes(ractu, _ficha(ruc="80012341"), "2026-04") == []
    assert v.periodos_en_mes(ractu, _ficha(ruc="80012345"), "2026-05") == ["2026"]   # dígito 5 -> may
    assert v.periodos_en_mes(ractu, _ficha(ruc="80012344"), "2026-04") == ["2026"]   # dígito 4 -> abr
    assert v.periodos_en_mes(ractu, _ficha(ruc="80012340"), "2026-10") == ["2026"]   # dígito 0 -> oct
    # Libro de Información Laboral del MTESS: marzo, por el año anterior
    lib = v.POR_SLUG["mtess_libro_anual"]
    assert v.periodos_en_mes(lib, fi, "2027-03") == ["2026"]
    assert v.periodos_en_mes(lib, fi, "2027-04") == []


# ---------------------------------------------------------------- estado + grilla
def test_marcar_y_estado(control):
    e = empresas.crear(control, "Aurora SA", "80017726-6")
    celda = v.marcar(control, e["slug"], "iva_f120", "2026-08",
                     {"presentado": True, "acuse": "AC-123", "monto_declarado": 4_500_000},
                     hoy="2026-09-15")                       # antes del vto. (21-sep)
    assert celda["estado"] == "azul" and celda["acuse"] == "AC-123"   # presentado, falta el pago
    assert celda["presentado_en"]                            # sello automático

    # idempotente + merge (no pisa lo anterior con None)
    v.marcar(control, e["slug"], "iva_f120", "2026-08", {"pagado": True, "boleta": "B-9"})
    est = v.estado_cliente_periodo(control, e["slug"], v.ficha_fiscal(empresas.obtener(control, e["slug"])),
                                   "2026-09", hoy="2026-09-25")
    iva = next(c for c in est if c["obligacion"] == "iva_f120")
    assert iva["presentado"] and iva["pagado"] and iva["acuse"] == "AC-123" and iva["boleta"] == "B-9"

    v.marcar(control, e["slug"], "iva_f120", "2026-08", {"no_aplica": True})
    est2 = v.estado_cliente_periodo(control, e["slug"], v.ficha_fiscal(empresas.obtener(control, e["slug"])),
                                    "2026-09", hoy="2026-09-25")
    assert next(c for c in est2 if c["obligacion"] == "iva_f120")["estado"] == "gris"


def test_calendario_semaforo_y_resumen(control):
    a = empresas.crear(control, "Aurora SA", "80017726-6")
    empresas.crear(control, "Beta SA", "80069090-7", ficha={"regimen_iva": "ninguno",
                                                            "regimen_renta": "ninguno"})
    cal = v.calendario(control, "2026-09", hoy="2026-09-25")
    assert cal["resumen"]["clientes"] == 2
    filas = {c["slug"]: c for c in cal["clientes"]}
    # Aurora: IVA de agosto vencido el 21-sep -> rojo
    assert filas["aurora_sa"]["celdas"]["iva_f120"]["estado"] == "rojo"
    # Beta sin IVA
    assert "iva_f120" not in filas["beta_sa"]["celdas"]
    assert cal["resumen"]["vencidas"] >= 1

    v.marcar(control, a["slug"], "iva_f120", "2026-08", {"presentado": True, "pagado": True})
    cal2 = v.calendario(control, "2026-09", hoy="2026-09-25")
    assert {c["slug"]: c for c in cal2["clientes"]}["aurora_sa"]["celdas"]["iva_f120"]["estado"] == "verde"


def test_calendario_cliente_indexa_por_mes_de_grilla_no_por_vence(control):
    """Si una cadena de feriados corre el vencimiento AL MES SIGUIENTE, la celda
    sigue apareciendo bajo el mes al que pertenece la obligación (columna de
    setiembre), no bajo el mes en que terminó cayendo el `vence` ya trasladado."""
    import datetime as dt
    from contabilidad import feriados as fer
    e = empresas.crear(control, "Aurora SA", "80017726-6", ficha={"es_agente_retencion": True})
    # F122 de agosto vence nominalmente el 7-sep-2026. Feriamos todo el resto
    # de setiembre + el primer día de octubre para forzar el traslado a octubre.
    d0 = dt.date(2026, 9, 7)
    while d0 <= dt.date(2026, 10, 1):
        fer.set_excepcion(control, d0.isoformat(), "Asueto de prueba", fuente="decreto")
        d0 += dt.timedelta(days=1)

    d = v.calendario_cliente(control, e["slug"], anio=2026, hoy="2026-09-01")
    ret = next(f for f in d["obligaciones"] if f["obligacion"] == "ret_iva_f122")
    assert "2026-09" in ret["celdas"]
    celda = ret["celdas"]["2026-09"][0]
    assert celda["periodo"] == "2026-08"
    assert celda["vence"] == "2026-10-02"   # el traslado cruzó a octubre...
    assert [c["periodo"] for c in ret["celdas"]["2026-09"]] == ["2026-08"]   # ...pero sigue en setiembre
    # la columna de octubre es la del período siguiente (setiembre), no un duplicado
    assert [c["periodo"] for c in ret["celdas"]["2026-10"]] == ["2026-09"]


def test_idu_no_se_aplica_a_nadie_sin_un_flag_dedicado(control):
    e = empresas.crear(control, "Corporativa SA", "80017726-6")   # juridica por defecto
    f = v.ficha_fiscal(empresas.obtener(control, e["slug"]))
    assert "ret_idu_f526" not in {o.slug for o in v.obligaciones_de(f)}


def test_calendario_scoping_por_usuario(control):
    from contabilidad import seguridad
    seguridad.crear_usuario(control, "juan", "Juan", "clave-larga-123", rol="CONTADOR")
    a = empresas.crear(control, "Cliente A", "80017726-6")
    empresas.crear(control, "Cliente B", "80012345-0")
    empresas.asignar(control, a["slug"], "juan")

    todo = v.calendario(control, "2026-09", hoy="2026-09-25")
    assert todo["resumen"]["clientes"] == 2                       # ADMIN / sin filtro
    mio = v.calendario(control, "2026-09", usuario="juan", rol="CONTADOR", hoy="2026-09-25")
    assert [c["slug"] for c in mio["clientes"]] == [a["slug"]]


def test_avisos_emite_tipo_retrocompatible(control):
    from contabilidad import honorarios
    e = empresas.crear(control, "Aurora SA", "80017726-6")
    honorarios.plan_set(control, e["slug"], 1_000_000)
    av = v.avisos(control, hoy="2026-09-25")
    tipos = {a["tipo"] for a in av["avisos"]}
    assert "iva_vencido" in tipos and av["criticos"] >= 1
    assert "honorario_sin_generar" in tipos

    v.marcar(control, e["slug"], "iva_f120", "2026-08", {"presentado": True})
    av2 = v.avisos(control, hoy="2026-09-25")
    assert not any(a["tipo"] == "iva_vencido" for a in av2["avisos"])


def test_avisos_ignora_obligaciones_dudosas(control):
    e = empresas.crear(control, "Con Empleados SA", "80017726-6",
                       ficha={"tiene_empleados": True})
    av = v.avisos(control, hoy="2026-09-25")
    # ips_obrero_patronal / mtess_reop son dudosas -> no avisan
    assert not any("ips" in a["tipo"] or "mtess" in a["tipo"] for a in av["avisos"])


def test_migrar_tarea_mes_iva(control):
    from contabilidad import estudio
    e = empresas.crear(control, "Aurora SA", "80017726-6")
    estudio.checklist_set(control, e["slug"], "2026-07", "iva", True, "presentado ok")
    n = v.migrar_tarea_mes_iva(control)
    assert n == 1
    fila = control.execute("SELECT * FROM presentacion WHERE empresa_slug=? AND obligacion='iva_f120'",
                           (e["slug"],)).fetchone()
    assert fila["presentado"] == 1 and fila["periodo"] == "2026-07"


# ------------------------------------------- reglas confirmadas con la DNIT (dic-2026)
def test_ire_simple_vence_el_tercer_mes_y_tiene_anticipos():
    # portal DNIT, Vencimiento Ley 6380/19: DJ 3er mes; anticipos abr/jun/ago/oct
    assert v.vencimiento("ire_simple_f501", "2026", "80012345", 12).startswith("2027-03")
    meses = [v.vencimiento("anticipo_ire_simple", f"2027-T{k}", "80012345", 12)[5:7]
             for k in (1, 2, 3, 4)]
    assert meses == ["04", "06", "08", "10"]
    simple = {o.slug for o in v.obligaciones_de(_ficha(regimen_renta="ire_simple"))}
    assert "anticipo_ire_simple" in simple and "anticipo_ire" not in simple
    exenta = {o.slug for o in v.obligaciones_de(
        _ficha(regimen_renta="ire_simple", exenta_anticipo_ire=True))}
    assert "anticipo_ire_simple" not in exenta
    ant = v.POR_SLUG["anticipo_ire_simple"]
    assert v.periodos_en_mes(ant, _ficha(regimen_renta="ire_simple"), "2027-06") == ["2027-T2"]


def test_anticipos_ire_general_con_otro_cierre():
    # cierre en junio: noviembre, enero, marzo y mayo (tabla del portal DNIT)
    meses = [v._mes_anticipo_ire(6, k) for k in (1, 2, 3, 4)]
    assert meses == [11, 1, 3, 5]


def test_eeff_usa_el_calendario_de_informativas():
    # RUC terminado en 0: DJ del IRE el 7 (perpetuo), EEFF el 8 (informativas)
    assert v.vencimiento("ire_anual_f500", "2026", "80012340", 12) == "2027-04-07"
    assert v.vencimiento("eeff_948", "2026", "80012340", 12) == "2027-04-08"


def test_reglas_confirmadas_ya_no_son_dudosas():
    for slug in ("reg_comprobantes_mensual", "anticipo_ire", "anticipo_ire_simple", "ire_simple_f501",
                 "resimple_pago", "resimple_f502", "irp_capital_f516", "ret_idu_f526"):
        assert not v.POR_SLUG[slug].dudoso, slug
    # Manual Maestro v3 (A2, A7, A10, A12): confirmadas
    for slug in ("reg_comprobantes_anual", "eeff_948", "ips_obrero_patronal", "ruc_actualizacion",
                 "mtess_libro_anual"):
        assert not v.POR_SLUG[slug].dudoso, slug
    assert v.POR_SLUG["mtess_reop"].dudoso                   # sin día fijo publicado
    assert "nomina_dnit" not in v.POR_SLUG                   # no existe ante la DNIT (A9)


# ---------------------------------------------------------------- Manual Maestro v3
def test_ips_vence_segun_la_zona_patronal():
    assert v.dia_ips("0001") == 11 and v.dia_ips("2") == 11
    assert v.dia_ips("0004") == 20 and v.dia_ips("0007") == 17
    assert v.dia_ips("0051") == 14 and v.dia_ips("01") == 14
    assert v.dia_ips("domestico") == 10
    assert v.dia_ips("") is None and v.dia_ips("0010") is None
    # sin zona cargada: mes sin día
    assert v.vencimiento("ips_obrero_patronal", "2026-08", "80012345") is None
    # zona 0003 -> día 20 del mes siguiente (20/09/2026 es domingo -> lunes 21)
    assert v.vencimiento("ips_obrero_patronal", "2026-08", "80012345", ips_zona="0003") == "2026-09-21"


def test_libro_laboral_mtess_ultimo_habil_de_marzo():
    # 31/03/2027 es miércoles -> ese mismo día
    assert v.vencimiento("mtess_libro_anual", "2026", None) == "2027-03-31"
    # 31/03/2029 es sábado -> se adelanta al viernes 30 (último hábil)
    assert v.vencimiento("mtess_libro_anual", "2028", None) <= "2029-03-30"


def test_eeff_solo_ire_general():
    assert not v.POR_SLUG["eeff_948"].aplica(_ficha(tipo_persona="juridica", regimen_renta="ire_simple"))
    assert v.POR_SLUG["eeff_948"].aplica(_ficha(tipo_persona="juridica", regimen_renta="ire_general"))


def test_registro_anual_956_usa_calendario_de_informativas():
    # RUC terminado en 0 -> día 8 de febrero (cierre diciembre)
    assert v.vencimiento("reg_comprobantes_anual", "2026", "80012340", 12) == "2027-02-08"


def test_ficha_guarda_la_zona_ips(control):
    e = empresas.crear(control, "Con IPS SA", "80017726-6",
                       ficha={"tiene_empleados": True, "ips_zona": "0006"})
    assert empresas.obtener(control, e["slug"])["ips_zona"] == "0006"
    import pytest as _pt
    with _pt.raises(empresas.ErrorEmpresa):
        empresas.actualizar(control, e["slug"], {"ips_zona": "zona-x"})
