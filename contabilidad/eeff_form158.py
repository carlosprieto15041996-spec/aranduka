"""Planilla de estados financieros para adjuntar al Formulario 158 (obligación 948).

Según el Manual Maestro 2026 (D2): el Form. 158 (RG 64/15) es una carátula y los
estados se adjuntan en una planilla nombrada ``<RUC sin DV>EF`` con el contenido
de la RG 49/2014: Balance General, Estado de Resultados, Flujo de Efectivo,
Variación del Patrimonio Neto y Cuadro de Revalúo/Depreciación, más las Notas.

Lo que NO se pudo confirmar (a revisar con el contador): el modelo oficial de los
Anexos 1–5 de la RG 49/14 (orden exacto de rubros y celdas) y si Marangatú acepta
.xlsx o exige .xls/.ods. Por eso la planilla sigue la estructura del plan de
cuentas paraguayo (1 Activo … 5 Egresos), es comparativa con el ejercicio
anterior y todos los totales son fórmulas, para poder pasarla al modelo oficial
copiando valores.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import config, reportes
from .export_excel import (_AZUL, _AZUL_CLARO, _CENTRO, _DER, _IZQ, _SUB_FILL, _TOT_FILL,
                           _guardar, _hoja, _num_fmt, _recuadro, _tabla)

# Rubros de presentación por clase y grupo del código paraguayo (numeración del
# manual del estudio, 1.01 / 1.02; `_clase_grupo` también entiende la anterior
# 1.1 / 1.2 de una cuenta que el usuario dejó con ese código).
_RUBROS_BG = [
    ("ACTIVO", [("1.01", "Activo corriente"), ("1.02", "Activo no corriente")]),
    ("PASIVO", [("2.01", "Pasivo corriente"), ("2.02", "Pasivo no corriente")]),
    ("PATRIMONIO NETO", [("3", "Patrimonio neto")]),
]

# Grupos del plan base sin cuenta madre propia (las 47xx no cuelgan de ninguna).
_GRUPOS_SIN_MADRE = {"1.01.03": "Otros créditos y créditos fiscales",
                     "2.01.03": "Deudas fiscales",
                     "2.01.04": "Remuneraciones y cargas sociales a pagar",
                     # numeración anterior (v1.101)
                     "1.1.3": "Créditos fiscales",
                     "2.1.3": "Remuneraciones y cargas sociales a pagar",
                     "2.1.4": "Deudas fiscales"}


def _clase_grupo(py: str) -> tuple[int, int, bool] | None:
    """(clase, grupo, numeración_nueva) de un código PY: '5.03.01' -> (5, 3, True),
    '5.4.01' -> (5, 4, False). None si no tiene forma de código PY."""
    partes = (py or "").split(".")
    if len(partes) < 2 or not (partes[0].isdigit() and partes[1].isdigit()):
        return None
    return int(partes[0]), int(partes[1]), len(partes[1]) >= 2


def ruc_sin_dv(con) -> str:
    return re.sub(r"\D", "", config.get(con, "fe_ruc", "") or "") or "RUC"


def nombre_archivo(con) -> str:
    return f"{ruc_sin_dv(con)}EF.xlsx"


def _codigos_py(con) -> dict:
    return {r["codigo"]: r["codigo_py"] for r in
            con.execute("SELECT codigo, codigo_py FROM cuenta")}


def _clave_orden(cod: str):
    return [int(p) if p.isdigit() else 0 for p in cod.split(".")]


def _periodo(desde, hasta):
    hasta = hasta or date.today().isoformat()
    desde = desde or hasta[:4] + "-01-01"
    return desde, hasta


def _anio_antes(iso: str) -> str:
    d = date.fromisoformat(iso)
    try:
        return d.replace(year=d.year - 1).isoformat()
    except ValueError:            # 29 de febrero
        return d.replace(year=d.year - 1, day=28).isoformat()


def _cabecera_comparativa(ws, actual, anterior):
    r = ws._fila
    for i, (t, w) in enumerate([("Código", 13), ("Concepto", 46),
                                (actual, 19), (anterior, 19)]):
        c = ws.cell(r, 1 + i, t)
        c.font = Font(bold=True, size=9, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=_AZUL)
        c.alignment = _CENTRO
        ws.column_dimensions[get_column_letter(1 + i)].width = w
    ws._fila = r + 1
    return r


def _fila(ws, dec, cod, nombre, va, vb, estilo=None):
    r = ws._fila
    ws.cell(r, 1, cod).alignment = _CENTRO
    ws.cell(r, 2, nombre).alignment = _IZQ
    for col, v in ((3, va), (4, vb)):
        c = ws.cell(r, col, v)
        c.number_format = _num_fmt(dec)
        c.alignment = _DER
    if estilo:
        for col in range(1, 5):
            cel = ws.cell(r, col)
            cel.fill = _TOT_FILL if estilo in ("total", "gran") else _SUB_FILL
            cel.font = Font(bold=True, size=(10 if estilo == "gran" else 9),
                            color=(_AZUL_CLARO if estilo == "titulo" else "000000"))
    ws._fila = r + 1
    return r


def _bloque(ws, dec, titulo, filas):
    """Título + filas de cuentas + total con =SUM. Devuelve la fila del total."""
    _fila(ws, dec, "", titulo, None, None, "titulo")
    r1 = ws._fila
    for f in filas:
        _fila(ws, dec, f["py"], f["nombre"], f["a"], f["b"])
    r2 = ws._fila - 1
    suma = (lambda L: f"=SUM({L}{r1}:{L}{r2})") if r2 >= r1 else (lambda L: 0)
    return _fila(ws, dec, "", f"Total {titulo.lower()}", suma("C"), suma("D"), "total")


def _comparar(actual: list, anterior: list, cpy: dict) -> list:
    """Une dos listados {cuenta, nombre, importe} por cuenta, con su código PY."""
    filas = {}
    for clave, lista in (("a", actual), ("b", anterior)):
        for x in lista:
            f = filas.setdefault(x["cuenta"], {"cuenta": x["cuenta"], "nombre": x["nombre"],
                                               "py": cpy.get(x["cuenta"]) or x["cuenta"],
                                               "a": 0.0, "b": 0.0})
            f[clave] = round(f[clave] + x["importe"], 2)
    return sorted(filas.values(), key=lambda f: (_clave_orden(f["py"]), f["cuenta"]))


def _rubro_bg(f, clasif) -> str:
    cg = _clase_grupo(f["py"])
    if cg and cg[0] in (1, 2, 3):
        return "3" if cg[0] == 3 else f"{cg[0]}.{cg[1]:02d}"
    # cuenta sin código paraguayo: usar la clasificación del balance
    pref = {"ACTIVO": "1", "PASIVO": "2"}.get(f.get("nat"), "3")
    if pref == "3":
        return "3"
    return f"{pref}.{'01' if clasif.get(f['cuenta'], 'corriente') == 'corriente' else '02'}"


# ------------------------------------------------------------------ hojas
def _balance(wb, con, dec, cpy, hasta, hasta_ant):
    bg_a = reportes.balance_general(con, hasta)
    bg_b = reportes.balance_general(con, hasta_ant)
    ws = _hoja(wb, con, "Balance General", f"Al {hasta}, comparativo con {hasta_ant}", primero=True)
    _cabecera_comparativa(ws, hasta, hasta_ant)
    ini = ws._fila - 1
    totales = {}
    for nat_titulo, rubros in _RUBROS_BG:
        nat = {"ACTIVO": "activo", "PASIVO": "pasivo"}.get(nat_titulo, "patrimonio")
        clasif = {x["cuenta"]: x.get("clasificacion") for x in bg_a[nat] + bg_b[nat]}
        filas = _comparar(bg_a[nat], bg_b[nat], cpy)
        for f in filas:
            f["nat"] = nat_titulo
        _fila(ws, dec, {"ACTIVO": "1", "PASIVO": "2"}.get(nat_titulo, "3"),
              nat_titulo, None, None, "titulo")
        subt = []
        for pref, nombre in rubros:
            sel = [f for f in filas if _rubro_bg(f, clasif) == pref]
            if nat_titulo == "PATRIMONIO NETO":
                sel.append({"py": "", "nombre": "Resultado del ejercicio (no asignado)",
                            "a": bg_a["resultado_ejercicio"], "b": bg_b["resultado_ejercicio"]})
            subt.append(_bloque(ws, dec, f"{pref} {nombre}" if pref != "3" else nombre, sel))
        totales[nat_titulo] = _fila(ws, dec, "", f"TOTAL {nat_titulo}",
                                    "=" + "+".join(f"C{r}" for r in subt),
                                    "=" + "+".join(f"D{r}" for r in subt), "gran")
        ws._fila += 1
    a, p, pn = totales["ACTIVO"], totales["PASIVO"], totales["PATRIMONIO NETO"]
    _fila(ws, dec, "", "TOTAL PASIVO + PATRIMONIO NETO", f"=C{p}+C{pn}", f"=D{p}+D{pn}", "gran")
    r = _fila(ws, dec, "", "Comprobación (activo − pasivo − patrimonio = 0)",
              f"=C{a}-C{p}-C{pn}", f"=D{a}-D{p}-D{pn}")
    for col in (2, 3, 4):
        ws.cell(r, col).font = Font(italic=True, size=9, color="7A8699")
    _recuadro(ws, ini, 1, ws._fila - 1, 4)
    ws.freeze_panes = ws.cell(ini + 1, 1)
    return bg_a


def _resultados(wb, con, dec, cpy, desde, hasta, desde_ant, hasta_ant):
    er_a = reportes.estado_resultados(con, desde, hasta, sin_regularizacion=True)
    er_b = reportes.estado_resultados(con, desde_ant, hasta_ant, sin_regularizacion=True)
    ws = _hoja(wb, con, "Estado de Resultados",
               f"Del {desde} al {hasta}, comparativo con {desde_ant} al {hasta_ant}")
    _cabecera_comparativa(ws, f"{desde[:4]}", f"{desde_ant[:4]}")
    ini = ws._fila - 1
    ing = _comparar(er_a["ingresos"], er_b["ingresos"], cpy)
    gas = _comparar(er_a["gastos"], er_b["gastos"], cpy)

    def grupo(f):
        cg = _clase_grupo(f["py"])
        if not cg:
            return None
        clase, g, nueva = cg
        if clase == 4:
            return "ventas" if g == 1 else "otros"
        if clase == 5:
            # manual: 5.01 costo, 5.02/5.04 operativos, 5.03 financieros;
            # numeración anterior: 5.1 costo, 5.4 financieros, el resto operativos
            if g == 1:
                return "costo"
            return "fin" if g == (3 if nueva else 4) else "oper"
        return None

    ventas = [f for f in ing if grupo(f) == "ventas"]
    otros_ing = [f for f in ing if grupo(f) != "ventas"]
    costo = [f for f in gas if grupo(f) == "costo"]
    oper = [f for f in gas if grupo(f) == "oper"]
    fin = [f for f in gas if grupo(f) == "fin"]
    otros_g = [f for f in gas if f not in costo and f not in oper and f not in fin]

    r_v = _bloque(ws, dec, "4.01 Ingresos operativos", ventas)
    r_c = _bloque(ws, dec, "5.01 Costo de ventas", costo)
    r_ub = _fila(ws, dec, "", "UTILIDAD BRUTA", f"=C{r_v}-C{r_c}", f"=D{r_v}-D{r_c}", "gran")
    r_o = _bloque(ws, dec, "Gastos operativos (5.02 y 5.04)", oper)
    r_ro = _fila(ws, dec, "", "RESULTADO OPERATIVO", f"=C{r_ub}-C{r_o}", f"=D{r_ub}-D{r_o}", "gran")
    r_oi = _bloque(ws, dec, "4.02 Otros ingresos", otros_ing)
    r_f = _bloque(ws, dec, "5.03 Gastos financieros", fin)
    r_og = _bloque(ws, dec, "Otros egresos", otros_g)
    _fila(ws, dec, "", "RESULTADO DEL EJERCICIO (antes del IRE)",
          f"=C{r_ro}+C{r_oi}-C{r_f}-C{r_og}", f"=D{r_ro}+D{r_oi}-D{r_f}-D{r_og}", "gran")
    _recuadro(ws, ini, 1, ws._fila - 1, 4)
    ws.freeze_panes = ws.cell(ini + 1, 1)
    return er_a


def _flujo(wb, con, dec, desde, hasta):
    fe = reportes.flujo_efectivo(con, desde, hasta)
    ws = _hoja(wb, con, "Flujo de Efectivo", f"Método indirecto · del {desde} al {hasta}")
    op, inv, fn = fe["operativo"], fe["inversion"], fe["financiacion"]
    filas = [
        {"c": "A. Actividades operativas", "v": None, "t": "titulo"},
        {"c": "Resultado del ejercicio", "v": op["resultado_neto"]},
        {"c": "(+) Depreciaciones (no implican salida de efectivo)", "v": op["depreciacion"]},
        {"c": "(±) Variación del capital de trabajo operativo", "v": op["variacion_capital_trabajo"]},
        {"c": "Flujo neto de actividades operativas", "t": "sub", "f": "A"},
        {"c": "B. Actividades de inversión", "v": None, "t": "titulo"},
        {"c": "(−) Adquisición de bienes de uso", "v": -inv["compras_activo_fijo"]},
        {"c": "Flujo neto de actividades de inversión", "t": "sub", "f": "B"},
        {"c": "C. Actividades de financiación", "v": None, "t": "titulo"},
        {"c": "(±) Variación de deudas financieras", "v": fn["variacion_deuda_financiera"]},
        {"c": "(±) Aportes / retiros de capital", "v": fn["variacion_capital"]},
        {"c": "Flujo neto de actividades de financiación", "t": "sub", "f": "C"},
    ]
    r = ws._fila
    for i, (t, w) in enumerate([("Concepto", 58), ("Importe", 20)]):
        c = ws.cell(r, 1 + i, t)
        c.font = Font(bold=True, size=9, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=_AZUL)
        c.alignment = _CENTRO
        ws.column_dimensions[get_column_letter(1 + i)].width = w
    ini = r
    r += 1
    sub, desde_r = {}, None
    for f in filas:
        ws.cell(r, 1, f["c"]).alignment = _IZQ
        if f.get("t") == "titulo":
            ws.cell(r, 1).font = Font(bold=True, size=9, color=_AZUL_CLARO)
            ws.cell(r, 1).fill = ws.cell(r, 2).fill = _SUB_FILL
            desde_r = r + 1
        elif f.get("t") == "sub":
            c = ws.cell(r, 2, f"=SUM(B{desde_r}:B{r - 1})")
            ws.cell(r, 1).font = c.font = Font(bold=True, size=9)
            ws.cell(r, 1).fill = c.fill = _TOT_FILL
            sub[f["f"]] = r
        else:
            ws.cell(r, 2, f["v"])
        ws.cell(r, 2).number_format = _num_fmt(dec)
        ws.cell(r, 2).alignment = _DER
        r += 1
    extra = [
        ("AUMENTO (DISMINUCIÓN) NETO DEL EFECTIVO", f"=B{sub['A']}+B{sub['B']}+B{sub['C']}"),
        ("Variación real de caja y bancos (control)", fe["variacion_caja_real"]),
        ("Diferencia (debe ser 0)", f"=B{r}-B{r + 1}"),
    ]
    for i, (t, v) in enumerate(extra):
        ws.cell(r, 1, t).alignment = _IZQ
        c = ws.cell(r, 2, v)
        c.number_format = _num_fmt(dec)
        c.alignment = _DER
        ws.cell(r, 1).font = c.font = Font(bold=(i == 0), italic=(i == 2), size=9,
                                           color=("7A8699" if i == 2 else "000000"))
        ws.cell(r, 1).fill = c.fill = _TOT_FILL if i == 0 else _SUB_FILL
        r += 1
    _recuadro(ws, ini, 1, r - 1, 2)
    ws._fila = r + 1
    return fe


def _patrimonio(wb, con, dec, desde, hasta):
    ep = reportes.estado_patrimonio(con, desde, hasta)
    apertura = (date.fromisoformat(desde) - timedelta(days=1)).isoformat()
    res_ini = reportes.balance_general(con, apertura)["resultado_ejercicio"]
    res_fin = reportes.balance_general(con, hasta)["resultado_ejercicio"]
    comps = [*ep["componentes"],
             {"componente": "Resultado no asignado", "saldo_inicial": res_ini,
              "saldo_final": res_fin}]
    ws = _hoja(wb, con, "Variación del Patrimonio", f"Del {desde} al {hasta}")
    cols = [{"t": "Concepto", "k": "concepto", "w": 34}]
    cols += [{"t": c["componente"], "k": f"c{i}", "num": True, "w": 18} for i, c in enumerate(comps)]
    ult = get_column_letter(1 + len(comps))
    cols.append({"t": "Total", "k": "total", "num": True, "w": 19,
                 "rowf": lambda L, r, r1: f"=SUM(B{r}:{ult}{r})"})
    filas = [
        {"concepto": f"Saldos al {apertura}", **{f"c{i}": c["saldo_inicial"] for i, c in enumerate(comps)}},
        {"concepto": "Movimientos del ejercicio",
         **{f"c{i}": round(c["saldo_final"] - c["saldo_inicial"], 2) for i, c in enumerate(comps)}},
    ]
    info = _tabla(ws, cols, filas, dec)
    # la fila "TOTALES" de _tabla es el saldo final: renombrarla
    ws.cell(info["tot"], 1, f"Saldos al {hasta}")
    return comps


def _cuadro_bienes(wb, con, dec, desde, hasta):
    p_ini, p_fin = desde[:7], hasta[:7]
    filas = []
    for a in con.execute("SELECT * FROM activo_fijo ORDER BY id"):
        if a["fecha_alta"] > hasta:
            continue
        if a["fecha_baja"] and a["fecha_baja"] < desde:
            continue

        def dep(cond, *p):
            return con.execute(
                "SELECT COALESCE(SUM(importe), 0) AS s FROM depreciacion "
                f"WHERE activo_fijo_id = ? AND {cond}", (a["id"], *p)).fetchone()["s"] or 0.0
        dep_ini = dep("periodo < ?", p_ini)
        dep_ej = dep("periodo BETWEEN ? AND ?", p_ini, p_fin)
        alta_ej = a["fecha_alta"] >= desde
        baja_ej = bool(a["fecha_baja"]) and desde <= a["fecha_baja"] <= hasta
        filas.append({
            "nombre": a["nombre"], "categoria": a["categoria"] or "",
            "fecha_alta": a["fecha_alta"], "vida": round(a["vida_util_meses"] / 12, 1),
            "inicial": 0 if alta_ej else round(a["valor_alta"], 2),
            "altas": round(a["valor_alta"], 2) if alta_ej else 0,
            "bajas": round(a["valor_alta"], 2) if baja_ej else 0,
            "revaluo": 0,
            "dep_ini": round(dep_ini, 2), "dep_ej": round(dep_ej, 2),
            "dep_bajas": round(dep_ini + dep_ej, 2) if baja_ej else 0,
        })
    ws = _hoja(wb, con, "Revalúo y Depreciación", f"Bienes de uso · del {desde} al {hasta}")
    _tabla(ws, [
        {"t": "Bien", "k": "nombre", "w": 30},
        {"t": "Categoría", "k": "categoria", "w": 16},
        {"t": "Alta", "k": "fecha_alta", "w": 11},
        {"t": "Vida útil (años)", "k": "vida", "w": 9, "align": "center"},
        {"t": "Valor al inicio", "k": "inicial", "num": True, "w": 15},
        {"t": "Altas", "k": "altas", "num": True, "w": 14},
        {"t": "Bajas", "k": "bajas", "num": True, "w": 14},
        {"t": "Revalúo", "k": "revaluo", "num": True, "w": 12},
        {"t": "Valor al cierre", "k": "cierre", "num": True, "w": 15,
         "rowf": lambda L, r, r1: f"={L['inicial']}{r}+{L['altas']}{r}-{L['bajas']}{r}+{L['revaluo']}{r}"},
        {"t": "Dep. acum. al inicio", "k": "dep_ini", "num": True, "w": 15},
        {"t": "Dep. del ejercicio", "k": "dep_ej", "num": True, "w": 14},
        {"t": "Dep. de bajas", "k": "dep_bajas", "num": True, "w": 13},
        {"t": "Dep. acum. al cierre", "k": "dep_cierre", "num": True, "w": 15,
         "rowf": lambda L, r, r1: f"={L['dep_ini']}{r}+{L['dep_ej']}{r}-{L['dep_bajas']}{r}"},
        {"t": "Valor neto al cierre", "k": "neto", "num": True, "w": 16,
         "rowf": lambda L, r, r1: f"={L['cierre']}{r}-{L['dep_cierre']}{r}"},
    ], filas, dec)
    nota = ws.cell(ws._fila, 1, "Aranduka no registra revalúos: la columna queda en 0 para "
                               "completarla si corresponde.")
    nota.font = Font(italic=True, size=8, color="7A8699")
    return filas


def _notas(wb, con, dec, cpy, desde, hasta, bg):
    ws = _hoja(wb, con, "Notas a los EEFF", f"Ejercicio del {desde} al {hasta}")
    ws.column_dimensions["A"].width = 13
    ws.column_dimensions["B"].width = 60
    ws.column_dimensions["C"].width = 20
    r = ws._fila
    falta = "[completar por el contador]"

    def titulo(t):
        nonlocal r
        c = ws.cell(r, 1, t)
        c.font = Font(bold=True, size=10, color=_AZUL)
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=3)
        r += 1

    def texto(t):
        nonlocal r
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=3)
        c = ws.cell(r, 1, t)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        c.font = Font(size=9)
        ws.row_dimensions[r].height = 15 * max(1, len(t) // 95 + 1)
        r += 1

    razon = config.get(con, "fe_razon_social", "") or ""
    ruc = f"{ruc_sin_dv(con)}-{config.get(con, 'fe_dv', '') or ''}"
    metodo_dep = sorted(row["metodo_depreciacion"] for row in
                        con.execute("SELECT DISTINCT metodo_depreciacion FROM activo_fijo"))
    nombres_met = {"LINEAL": "línea recta", "SALDO_DECRECIENTE": "doble saldo decreciente",
                   "SUMA_DIGITOS": "suma de dígitos"}

    titulo("Nota 1. Información general")
    texto(f"{razon}, RUC {ruc}. Actividad principal: {falta}.")
    r += 1
    titulo("Nota 2. Bases de preparación")
    texto(f"Los estados financieros corresponden al ejercicio del {desde} al {hasta}, se presentan "
          "en guaraníes y en forma comparativa con el ejercicio anterior. Se prepararon según las "
          f"normas contables vigentes en Paraguay y la normativa de la DNIT. {falta}")
    r += 1
    titulo("Nota 3. Políticas contables")
    texto("Bienes de uso: al costo de adquisición, depreciados por el método de "
          + (", ".join(nombres_met.get(m, m) for m in metodo_dep) or "línea recta")
          + " según su vida útil. Para el IRE se aplican las vidas útiles y el método lineal "
            "de la reglamentación (ver diferencia en la liquidación del IRE).")
    texto(f"Existencias: {falta} (método de costeo). Ingresos y gastos: por lo devengado.")
    r += 1

    n = 4
    for nat in ("activo", "pasivo", "patrimonio"):
        grupos: dict[str, list] = {}
        for x in bg[nat]:
            if abs(x["importe"]) < 0.005:
                continue
            py = cpy.get(x["cuenta"]) or x["cuenta"]
            partes = py.split(".")
            clave = ".".join(partes[:-1]) if len(partes) >= 3 else py
            grupos.setdefault(clave, []).append((py, x["nombre"], x["importe"], x["cuenta"]))
        for clave in sorted(grupos, key=_clave_orden):
            # nombre del grupo: la cuenta con ese código PY o, si no existe, la madre
            g = con.execute("SELECT nombre FROM cuenta WHERE codigo_py = ?", (clave,)).fetchone()
            if g is None:
                g = con.execute(
                    "SELECT p.nombre FROM cuenta c JOIN cuenta p ON p.codigo = c.codigo_padre "
                    "WHERE c.codigo = ?", (grupos[clave][0][3],)).fetchone()
            nombre_g = g["nombre"] if g else _GRUPOS_SIN_MADRE.get(clave, "")
            titulo(f"Nota {n}. {clave} {nombre_g}".rstrip())
            r_ini = r
            for py, nom, imp, _c in sorted(grupos[clave], key=lambda t: _clave_orden(t[0])):
                ws.cell(r, 1, py).alignment = _CENTRO
                ws.cell(r, 2, nom).alignment = _IZQ
                c = ws.cell(r, 3, imp)
                c.number_format = _num_fmt(dec)
                c.alignment = _DER
                r += 1
            ws.cell(r, 2, "Total").font = Font(bold=True, size=9)
            c = ws.cell(r, 3, f"=SUM(C{r_ini}:C{r - 1})")
            c.number_format = _num_fmt(dec)
            c.font = Font(bold=True, size=9)
            c.alignment = _DER
            for col in (1, 2, 3):
                ws.cell(r, col).fill = _TOT_FILL
            _recuadro(ws, r_ini, 1, r, 3)
            r += 2
            n += 1
    ep = reportes.estado_patrimonio(con, desde, hasta)
    acum = next((c for c in ep["componentes"] if c["componente"] == "Resultados acumulados"), None)

    def gs(x):
        return f"{x or 0:,.0f}".replace(",", ".")
    titulo(f"Nota {n}. Composición y destino de utilidades y reservas (RG DNIT 49/2026)")
    texto(f"Resultados acumulados al inicio: {gs(acum and acum['saldo_inicial'])}; al cierre: "
          f"{gs(acum and acum['saldo_final'])}. Resultado del ejercicio: {gs(ep['resultado_periodo'])}. "
          "Detallar por ejercicio de origen: lo distribuido (fecha, acta e IDU retenido), lo "
          "capitalizado, la reserva legal, las reservas facultativas y lo que queda a disposición "
          f"de la asamblea. {falta}")
    r += 1
    n += 1
    titulo(f"Nota {n}. Contingencias y hechos posteriores al cierre")
    texto(falta)
    ws._fila = r


def generar(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    desde, hasta = _periodo(desde, hasta)
    desde_ant, hasta_ant = _anio_antes(desde), _anio_antes(hasta)
    cpy = _codigos_py(con)
    wb = Workbook()
    bg = _balance(wb, con, dec, cpy, hasta, hasta_ant)
    _resultados(wb, con, dec, cpy, desde, hasta, desde_ant, hasta_ant)
    _flujo(wb, con, dec, desde, hasta)
    _patrimonio(wb, con, dec, desde, hasta)
    _cuadro_bienes(wb, con, dec, desde, hasta)
    _notas(wb, con, dec, cpy, desde, hasta, bg)
    return _guardar(wb)
