"""Exportación de libros e informes a Excel (.xlsx) con presentación de trabajo contable.

Cada archivo lleva:
- el **logo** del sistema en la esquina y el encabezado (empresa · informe · período) centrado;
- las tablas dentro de un **recuadro** (bordes), con títulos de columna centrados y los
  importes alineados a la derecha (formato contable, negativos en rojo entre paréntesis);
- **fórmulas de Excel reales** en subtotales, totales y columnas derivadas (saldos,
  saldo deudor/acreedor, IVA a pagar…), de modo que el archivo recalcula solo.

Requiere `openpyxl`; el logo requiere además `pillow` (si falta, se omite el logo).
"""
from __future__ import annotations

import io
import sqlite3
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

from . import config, libros_fiscales as lf, marangatu as mg, reportes

_LOGO = Path(__file__).resolve().parent / "assets" / "aranduka-logo.png"

_AZUL = "1F3864"
_AZUL_CLARO = "2F5597"
_H_FILL = PatternFill("solid", fgColor="DCE6F1")
_SUB_FILL = PatternFill("solid", fgColor="EAEFF7")
_TOT_FILL = PatternFill("solid", fgColor="D9E2F3")
_MED = Side(style="medium", color=_AZUL)
_THIN = Side(style="thin", color="B7C3D9")
_BORDE = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

_CENTRO = Alignment(horizontal="center", vertical="center", wrap_text=True)
_DER = Alignment(horizontal="right", vertical="center")
_IZQ = Alignment(horizontal="left", vertical="center", wrap_text=True)


def _num_fmt(dec: int) -> str:
    cuerpo = "#,##0" if dec == 0 else "#,##0." + "0" * dec
    return f"{cuerpo};[Red]({cuerpo})"


def _empresa(con):
    return config.get(con, "fe_razon_social", "Empresa")


def _alinear(col: dict):
    if col.get("align") == "left":
        return _IZQ
    if col.get("num"):
        return _DER
    if col.get("align") == "right":
        return _DER
    if col.get("w", 16) >= 30:          # columnas anchas (concepto, cuenta) → izquierda
        return _IZQ
    return _CENTRO


def _hoja(wb, con, titulo, subtitulo, primero=False):
    ws = wb.active if primero else wb.create_sheet()
    ws.title = titulo[:31]
    ws.sheet_view.showGridLines = False

    ncol = 8   # ancho mínimo del bloque de encabezado; se amplía luego si hace falta
    ini = 2    # el encabezado de texto arranca en la col B (la A queda para el logo)

    try:
        from openpyxl.drawing.image import Image as XLImage
        if _LOGO.exists():
            img = XLImage(str(_LOGO))
            img.width = img.height = 88
            ws.add_image(img, "A1")
            ws.column_dimensions["A"].width = 13
            for r in range(1, 5):
                ws.row_dimensions[r].height = 18
    except Exception:
        pass

    def _cab(fila, texto, **kw):
        ws.merge_cells(start_row=fila, start_column=ini, end_row=fila, end_column=ncol)
        c = ws.cell(fila, ini, texto)
        c.alignment = _CENTRO
        c.font = Font(**kw)

    _cab(1, _empresa(con), bold=True, size=15, color=_AZUL)
    _cab(2, titulo.upper(), bold=True, size=12, color=_AZUL_CLARO)
    _cab(3, subtitulo, italic=True, size=9, color="5B6472")
    _cab(4, f"Generado por Aranduka · {date.today().isoformat()}", size=8, color="9AA0AA")

    ws._fila = 6
    return ws


def _col_letras(cols, base=1):
    return {c.get("k", c.get("t")): get_column_letter(base + i) for i, c in enumerate(cols)}


def _recuadro(ws, r1, c1, r2, c2):
    """Bordes: caja exterior media + rejilla interior fina."""
    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            cel = ws.cell(r, c)
            cel.border = Border(
                left=_MED if c == c1 else _THIN,
                right=_MED if c == c2 else _THIN,
                top=_MED if r == r1 else _THIN,
                bottom=_MED if r == r2 else _THIN,
            )


def _tabla(ws, cols, filas, dec, *, totales=None, sumar=None, extras=None,
           base_col=1, titulo_bloque=None):
    """Escribe una tabla con recuadro y fórmulas.

    cols  : [{t, k|v, num, w, align, rowf, totf}]
        rowf(letras, fila) -> "=..."   fórmula por celda de datos de esa columna
        totf(letras, r1, r2) -> "=..." fórmula de la fila de totales de esa columna
    sumar : claves cuyo total es =SUM(rango) (por defecto, todas las columnas `num`)
    extras: [{label, valores:{clave:"=..."|num}, estilo:"sub"|"check"}] filas al pie
    """
    fmt = _num_fmt(dec)
    letras_all = _col_letras(cols, base_col)
    sumar = sumar if sumar is not None else [c.get("k", c["t"]) for c in cols if c.get("num")]
    r = ws._fila

    if titulo_bloque:
        ws.merge_cells(start_row=r, start_column=base_col, end_row=r,
                       end_column=base_col + len(cols) - 1)
        cel = ws.cell(r, base_col, titulo_bloque)
        cel.font = Font(bold=True, size=10, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor=_AZUL_CLARO)
        cel.alignment = Alignment(horizontal="left", vertical="center")
        r += 1

    r_head = r
    for i, c in enumerate(cols):
        cel = ws.cell(r, base_col + i, c["t"])
        cel.font = Font(bold=True, size=9, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor=_AZUL)
        cel.alignment = _CENTRO
        ws.column_dimensions[get_column_letter(base_col + i)].width = c.get("w", 16)
    r += 1

    r1_data = r
    for fila in filas:
        for i, c in enumerate(cols):
            clave = c.get("k", c["t"])
            v = None
            if "rowf" in c:
                v = c["rowf"](letras_all, r, r1_data)
            if v is None and "v" in c:
                v = c["v"](fila)
            elif v is None:
                v = fila.get(clave)
            cel = ws.cell(r, base_col + i, v)
            cel.alignment = _alinear(c)
            if c.get("num"):
                cel.number_format = c.get("fmt", fmt)
        r += 1
    r2_data = r - 1

    r_tot = None
    if totales is not None or sumar:
        r_tot = r
        for i, c in enumerate(cols):
            clave = c.get("k", c["t"])
            L = get_column_letter(base_col + i)
            if "totf" in c:
                v = c["totf"](letras_all, r1_data, r2_data)
            elif c.get("num") and clave in sumar and r2_data >= r1_data:
                v = f"=SUM({L}{r1_data}:{L}{r2_data})"
            elif totales and clave in totales:
                v = totales[clave]
            else:
                v = "TOTALES" if i == 0 else None
            cel = ws.cell(r, base_col + i, v)
            cel.font = Font(bold=True, size=9)
            cel.fill = _TOT_FILL
            cel.alignment = _alinear(c) if c.get("num") or i else _CENTRO
            if c.get("num"):
                cel.number_format = c.get("fmt", fmt)
        r += 1

    for ex in (extras or []):
        for i, c in enumerate(cols):
            clave = c.get("k", c["t"])
            v = ex.get("valores", {}).get(clave)
            if v is None and i == 0:
                v = ex["label"]
            cel = ws.cell(r, base_col + i, v)
            cel.font = Font(bold=(ex.get("estilo") != "check"), italic=(ex.get("estilo") == "check"),
                            size=9, color=("7A8699" if ex.get("estilo") == "check" else "000000"))
            cel.fill = _SUB_FILL
            cel.alignment = _alinear(c) if c.get("num") or i else _IZQ
            if c.get("num"):
                cel.number_format = fmt
        r += 1

    _recuadro(ws, r_head, base_col, r - 1, base_col + len(cols) - 1)
    if r_tot:
        for i in range(len(cols)):
            ws.cell(r_tot, base_col + i).border = Border(
                left=_MED if i == 0 else _THIN, right=_MED if i == len(cols) - 1 else _THIN,
                top=Side("double", color=_AZUL), bottom=_THIN)

    ws.freeze_panes = ws.cell(r1_data, base_col + 1)
    ws._fila = r + 1
    return {"r1": r1_data, "r2": r2_data, "tot": r_tot, "letras": letras_all}


def _pagina(ws, apaisado=False):
    ws.page_setup.orientation = "landscape" if apaisado else "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_options.horizontalCentered = True
    ws.print_title_rows = "1:5"
    # cada hoja impresa lleva su número de folio (libros en hojas sueltas, Ley 3228/2007)
    ws.oddFooter.center.text = "Folio &P"
    ws.oddFooter.center.size = 8
    ws.oddFooter.right.text = "&A"
    ws.oddFooter.right.size = 7


def _foliar(wb, con):
    """Libros oficiales (diario, mayor): la numeración de folios sigue desde
    `libro_folio_inicial` (config), para continuar la del libro rubricado."""
    try:
        ini = int(config.get(con, "libro_folio_inicial", "1") or 1)
    except (TypeError, ValueError):
        ini = 1
    for ws in wb.worksheets:
        ws.page_setup.firstPageNumber = ini
        ws.page_setup.useFirstPageNumber = True


def _guardar(wb) -> bytes:
    for ws in wb.worksheets:
        if ws.max_column > 7:
            _pagina(ws, apaisado=ws.max_column >= 9)
        else:
            _pagina(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ informes
def plan_cuentas(con, desde=None, hasta=None) -> bytes:
    from . import cuentas as _cu
    dec = config.get_int(con, "moneda_decimales", 2)
    from . import plan_py
    lista = _cu.listar(con)
    py = plan_py.equivalencias(con)
    may = reportes.libro_mayor(con, desde, hasta)
    saldos = {c["cuenta"]: c["saldo_final"] for c in may["cuentas"]}
    wb = Workbook()
    ws = _hoja(wb, con, "Plan de Cuentas",
               f"{len(lista)} cuentas · saldos al {may['hasta'] or date.today().isoformat()}", primero=True)
    filas = [{
        "codigo": r["codigo"], "py": py.get(r["codigo"], ""), "nombre": r["nombre"],
        "naturaleza": r["naturaleza"].capitalize(),
        "tipo": "Imputable" if r["imputable"] else "Grupo",
        "saldo": saldos.get(r["codigo"]) if r["imputable"] else None,
    } for r in lista]
    _tabla(ws, [
        {"t": "Código", "k": "codigo", "w": 12, "align": "center"},
        {"t": "Código PY", "k": "py", "w": 12, "align": "center"},
        {"t": "Cuenta", "k": "nombre", "w": 44},
        {"t": "Naturaleza", "k": "naturaleza", "w": 14},
        {"t": "Tipo", "k": "tipo", "w": 12},
        {"t": "Saldo actual", "k": "saldo", "num": True, "w": 18},
    ], filas, dec, sumar=[])
    return _guardar(wb)


def libro_diario(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    d = lf.libro_diario(con, desde, hasta)
    wb = Workbook()
    ws = _hoja(wb, con, "Libro Diario", f"Período {d['desde']} a {d['hasta']}", primero=True)
    filas = []
    for a in d["asientos"]:
        for i, m in enumerate(a["movimientos"]):
            filas.append({"fecha": a["fecha"] if i == 0 else "", "nro": a["id"] if i == 0 else "",
                          "cuenta": m["cuenta"], "nombre": m["nombre"],
                          "concepto": a["concepto"] if i == 0 else "",
                          "debe": m["debe"] or None, "haber": m["haber"] or None})
    info = _tabla(ws, [
        {"t": "Fecha", "k": "fecha", "w": 12}, {"t": "Nº", "k": "nro", "w": 6},
        {"t": "Código", "k": "cuenta", "w": 11, "align": "center"},
        {"t": "Cuenta", "k": "nombre", "w": 34}, {"t": "Concepto", "k": "concepto", "w": 36},
        {"t": "Debe", "k": "debe", "num": True, "w": 16},
        {"t": "Haber", "k": "haber", "num": True, "w": 16},
    ], filas, dec)
    L = info["letras"]
    _fila_control(ws, dec, f'={L["debe"]}{info["tot"]}-{L["haber"]}{info["tot"]}',
                  "Descuadre (Debe − Haber, debe ser 0)", ncols=7)
    _foliar(wb, con)
    return _guardar(wb)


def _fila_control(ws, dec, formula, etiqueta, ncols=6):
    r = ws._fila + 1
    ws.cell(r, 1, etiqueta).font = Font(italic=True, size=9, color="7A8699")
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncols - 1)
    c = ws.cell(r, ncols, formula)
    c.number_format = _num_fmt(dec)
    c.font = Font(bold=True, size=9)
    c.alignment = _DER
    ws._fila = r


def libro_mayor(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    data = reportes.libro_mayor(con, desde, hasta)
    wb = Workbook()
    ws = _hoja(wb, con, "Libro Mayor",
               f"Período {data['desde'] or 'inicio'} a {data['hasta']}", primero=True)
    # saldo con arrastre: 1ª fila = saldo anterior (valor); resto = saldo previo + debe - haber
    saldo_col = {"t": "Saldo", "k": "s", "num": True, "w": 16,
                 "rowf": lambda L, r, r1: (None if r == r1
                 else f"={L['s']}{r-1}+N({L['d']}{r})-N({L['h']}{r})"),
                 "totf": lambda L, r1, r2: f"={L['s']}{r2}"}
    cols = [
        {"t": "Fecha", "k": "f", "w": 12}, {"t": "Asiento", "k": "as", "w": 9, "align": "center"},
        {"t": "Concepto", "k": "co", "w": 42},
        {"t": "Debe", "k": "d", "num": True, "w": 15}, {"t": "Haber", "k": "h", "num": True, "w": 15},
        saldo_col,
    ]
    for c in data["cuentas"]:
        filas = [{"f": "", "as": "", "co": "Saldo anterior", "d": None, "h": None,
                  "s": c["saldo_anterior"]}]
        for m in c["movimientos"]:
            filas.append({"f": m["fecha"], "as": m["asiento_id"], "co": m["concepto"],
                          "d": m["debe"] or None, "h": m["haber"] or None, "s": None})
        _tabla(ws, cols, filas, dec, sumar=["d", "h"],
               titulo_bloque=f"{c['cuenta']} · {c['nombre']}  ({c['naturaleza'].lower()})")
    _foliar(wb, con)
    return _guardar(wb)


def sumas_y_saldos(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    r = reportes.balance_comprobacion(con, desde, hasta)
    wb = Workbook()
    ws = _hoja(wb, con, "Balance de Sumas y Saldos",
               f"Período {desde or 'inicio'} a {hasta or date.today().isoformat()}", primero=True)
    info = _tabla(ws, [
        {"t": "Código", "k": "cuenta", "w": 11, "align": "center"},
        {"t": "Cuenta", "k": "nombre", "w": 40},
        {"t": "Sumas Debe", "k": "debe", "num": True, "w": 16},
        {"t": "Sumas Haber", "k": "haber", "num": True, "w": 16},
        {"t": "Saldo Deudor", "k": "saldo_deudor", "num": True, "w": 16,
         "rowf": lambda L, r, r1: f'=IF({L["debe"]}{r}-{L["haber"]}{r}>0,{L["debe"]}{r}-{L["haber"]}{r},0)'},
        {"t": "Saldo Acreedor", "k": "saldo_acreedor", "num": True, "w": 16,
         "rowf": lambda L, r, r1: f'=IF({L["haber"]}{r}-{L["debe"]}{r}>0,{L["haber"]}{r}-{L["debe"]}{r},0)'},
    ], r["filas"], dec)
    L = info["letras"]
    t = info["tot"]
    _fila_control(ws, dec,
                  f'=({L["debe"]}{t}-{L["haber"]}{t})+({L["saldo_deudor"]}{t}-{L["saldo_acreedor"]}{t})',
                  "Comprobación (sumas y saldos cuadrados = 0)", ncols=6)
    return _guardar(wb)


def _bloque_estado(ws, con, dec, secciones):
    """Bloque tipo estado financiero, 3 columnas (Código · Concepto · Importe) en recuadro.

    secciones: lista de (titulo, filas[{'c','n','v'}])  ó  (titulo, filas, total)
        total = "sum" (por defecto) | None (sin fila de total) | callable(marcadores)->"=..."
    Devuelve {titulo: fila_del_total} para encadenar fórmulas.
    """
    base = ws._fila
    r = base
    for i, (t, w) in enumerate([("Código", 12), ("Concepto", 48), ("Importe", 20)]):
        cel = ws.cell(r, 1 + i, t); cel.font = Font(bold=True, size=9, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor=_AZUL); cel.alignment = _CENTRO
        ws.column_dimensions[get_column_letter(1 + i)].width = w
    r += 1
    marc = {}
    for sec in secciones:
        titulo, filas = sec[0], sec[1]
        total = sec[2] if len(sec) > 2 else "sum"
        cel = ws.cell(r, 1, titulo); cel.font = Font(bold=True, size=9, color=_AZUL_CLARO)
        for c in (1, 2, 3):
            ws.cell(r, c).fill = _SUB_FILL
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        r += 1
        r_ini = r
        for f in filas:
            ws.cell(r, 1, f.get("c", "")).alignment = _CENTRO
            ws.cell(r, 2, f["n"]).alignment = _IZQ
            cv = ws.cell(r, 3, f["v"]); cv.number_format = _num_fmt(dec); cv.alignment = _DER
            r += 1
        r_fin = r - 1
        if total is not None:
            etq = titulo if titulo.upper().startswith("TOTAL") else f"Total {titulo.lower()}"
            cel = ws.cell(r, 2, etq); cel.font = Font(bold=True, size=9)
            for c in (1, 2, 3):
                ws.cell(r, c).fill = _TOT_FILL
            cv = ws.cell(r, 3)
            cv.value = (total(marc, r_ini, r_fin) if callable(total)
                        else (f"=SUM(C{r_ini}:C{r_fin})" if r_fin >= r_ini else 0))
            cv.number_format = _num_fmt(dec); cv.font = Font(bold=True, size=9); cv.alignment = _DER
            marc[titulo] = r
            r += 1
    _recuadro(ws, base, 1, r - 1, 3)
    ws.freeze_panes = ws.cell(base + 1, 1)
    ws._fila = r + 1
    return marc


def estados_financieros(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    per = f"{desde or 'inicio'} a {hasta or date.today().isoformat()}"
    wb = Workbook()

    er = reportes.estado_resultados(con, desde, hasta, sin_regularizacion=True)
    ws = _hoja(wb, con, "Estado de Resultados", f"Período {per}", primero=True)
    ventas = [{"c": i["cuenta"], "n": i["nombre"], "v": i["importe"]}
              for i in er["ingresos"] if i["cuenta"].startswith("70")]
    otros_ing = [{"c": i["cuenta"], "n": i["nombre"], "v": i["importe"]}
                 for i in er["ingresos"] if not i["cuenta"].startswith("70")]
    costo = [{"c": g["cuenta"], "n": g["nombre"], "v": g["importe"]}
             for g in er["gastos"] if g["cuenta"][:2] in ("60", "61")]
    oper = [{"c": g["cuenta"], "n": g["nombre"], "v": g["importe"]}
            for g in er["gastos"] if g["cuenta"][:2] in ("62", "64", "68")]
    otros_g = [{"c": g["cuenta"], "n": g["nombre"], "v": g["importe"]}
               for g in er["gastos"] if g["cuenta"][:2] not in ("60", "61", "62", "64", "68")]
    secs = [("INGRESOS POR VENTAS", ventas), ("COSTO DE VENTAS", costo),
            ("GASTOS OPERATIVOS", oper)]
    if otros_ing:
        secs.append(("OTROS INGRESOS", otros_ing))
    if otros_g:
        secs.append(("OTROS GASTOS", otros_g))
    m = _bloque_estado(ws, con, dec, secs)
    _linea_resultado(ws, dec, "UTILIDAD BRUTA",
                     f"=C{m['INGRESOS POR VENTAS']}-C{m['COSTO DE VENTAS']}")
    op = f"=C{m['INGRESOS POR VENTAS']}-C{m['COSTO DE VENTAS']}-C{m['GASTOS OPERATIVOS']}"
    _linea_resultado(ws, dec, "RESULTADO OPERATIVO", op)
    res = op
    if otros_ing:
        res += f"+C{m['OTROS INGRESOS']}"
    if otros_g:
        res += f"-C{m['OTROS GASTOS']}"
    _linea_resultado(ws, dec, "RESULTADO DEL EJERCICIO", res, destacado=True)

    bg = reportes.balance_general(con, hasta)
    ws = _hoja(wb, con, "Balance General", f"Al {hasta or date.today().isoformat()}")
    act = [{"c": a["cuenta"], "n": a["nombre"], "v": a["importe"]} for a in bg["activo"]]
    pas = [{"c": p["cuenta"], "n": p["nombre"], "v": p["importe"]} for p in bg["pasivo"]]
    pat = [{"c": p["cuenta"], "n": p["nombre"], "v": p["importe"]} for p in bg["patrimonio"]]
    pat.append({"c": "", "n": "Resultado del ejercicio", "v": bg["resultado_ejercicio"]})
    mb = _bloque_estado(ws, con, dec, [("ACTIVO", act), ("PASIVO", pas),
                                       ("PATRIMONIO NETO", pat)])
    _linea_resultado(ws, dec, "TOTAL PASIVO + PATRIMONIO",
                     f"=C{mb['PASIVO']}+C{mb['PATRIMONIO NETO']}")
    _linea_resultado(ws, dec, "COMPROBACIÓN (ACTIVO − PASIVO − PATRIMONIO = 0)",
                     f"=C{mb['ACTIVO']}-C{mb['PASIVO']}-C{mb['PATRIMONIO NETO']}", check=True)
    return _guardar(wb)


def _linea_resultado(ws, dec, etiqueta, formula, destacado=False, check=False):
    r = ws._fila
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
    e = ws.cell(r, 1, etiqueta)
    e.font = Font(bold=not check, italic=check, size=(10 if destacado else 9),
                  color=("7A8699" if check else _AZUL))
    e.alignment = _IZQ
    v = ws.cell(r, 3, formula)
    v.number_format = _num_fmt(dec)
    v.font = Font(bold=not check, size=(10 if destacado else 9))
    v.alignment = _DER
    for c in (1, 2, 3):
        ws.cell(r, c).fill = _TOT_FILL if destacado else _SUB_FILL
        ws.cell(r, c).border = Border(top=Side("double" if destacado else "thin", color=_AZUL),
                                      left=_MED if c == 1 else _THIN, right=_MED if c == 3 else _THIN,
                                      bottom=_THIN)
    ws._fila = r + 2


def _libro_iva_cols(dec):
    return [
        {"t": "Fecha", "k": "fecha", "w": 12},
        {"t": "Comprobante", "k": "comprobante", "w": 20, "align": "center"},
        {"t": "Timbrado", "k": "timbrado", "w": 12, "align": "center"},
        {"t": "RUC", "k": "ruc", "w": 14, "align": "center"},
        {"t": "Nombre / Razón social", "k": "tercero", "w": 32},
        {"t": "Grav. 10%", "k": "gravado_10", "num": True, "w": 14},
        {"t": "IVA 10%", "k": "iva_10", "num": True, "w": 13},
        {"t": "Grav. 5%", "k": "gravado_5", "num": True, "w": 13},
        {"t": "IVA 5%", "k": "iva_5", "num": True, "w": 12},
        {"t": "Exentas", "k": "exento", "num": True, "w": 13},
        {"t": "Exportación", "k": "exportacion", "num": True, "w": 14},
        {"t": "Total", "k": "total", "num": True, "w": 15,
         "rowf": lambda L, r, r1: f"=SUM({L['gravado_10']}{r}:{L['exportacion']}{r})"},
    ]


def libro_iva(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    ventas = lf.libro_iva_ventas(con, desde, hasta)
    compras = lf.libro_iva_compras(con, desde, hasta)
    res = lf.resumen_iva(con, desde, hasta)
    wb = Workbook()
    for tit, libro in (("Libro IVA Ventas", ventas), ("Libro IVA Compras", compras)):
        ws = _hoja(wb, con, tit, f"Período {libro['desde']} a {libro['hasta']}",
                   primero=tit.endswith("Ventas"))
        _tabla(ws, _libro_iva_cols(dec), libro["filas"], dec)

    ws = _hoja(wb, con, "Resumen IVA - Form. 120", f"Período {res['desde']} a {res['hasta']}")
    _ivatot = lambda mk, ri, rf: f"=C{ri+1}+C{ri+3}"   # IVA (fila 2) + IVA (fila 4) de la sección
    m = _bloque_estado(ws, con, dec, [
        ("DÉBITO FISCAL (ventas)", [
            {"c": "", "n": "Ventas gravadas 10%", "v": res["ventas"]["gravado_10"]},
            {"c": "", "n": "IVA débito 10%", "v": res["ventas"]["iva_10"]},
            {"c": "", "n": "Ventas gravadas 5%", "v": res["ventas"]["gravado_5"]},
            {"c": "", "n": "IVA débito 5%", "v": res["ventas"]["iva_5"]},
        ], _ivatot),
        ("CRÉDITO FISCAL (compras)", [
            {"c": "", "n": "Compras gravadas 10%", "v": res["compras"]["gravado_10"]},
            {"c": "", "n": "IVA crédito 10%", "v": res["compras"]["iva_10"]},
            {"c": "", "n": "Compras gravadas 5%", "v": res["compras"]["gravado_5"]},
            {"c": "", "n": "IVA crédito 5%", "v": res["compras"]["iva_5"]},
        ], _ivatot),
    ])
    cred_row = m["CRÉDITO FISCAL (compras)"]
    if res.get("prorrateo"):
        cred_row = ws._fila
        _linea_resultado(ws, dec,
                         f"Crédito fiscal deducible (prorrateo {res['prorrateo']['factor']*100:.2f}%, "
                         f"bruto {res['credito_fiscal']:,.0f})".replace(",", "."),
                         res["credito_fiscal_deducible"])
    _linea_resultado(ws, dec, f"IVA DEL PERÍODO — {res['resultado']}",
                     f"=C{m['DÉBITO FISCAL (ventas)']}-C{cred_row}",
                     destacado=True)
    return _guardar(wb)


def cierre_mensual(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    per = f"{desde or 'inicio'} a {hasta or date.today().isoformat()}"
    wb = Workbook()

    d = lf.libro_diario(con, desde, hasta)
    ws = _hoja(wb, con, "Diario", f"Período {per}", primero=True)
    filas = []
    for a in d["asientos"]:
        for i, m in enumerate(a["movimientos"]):
            filas.append({"fecha": a["fecha"] if i == 0 else "", "nro": a["id"] if i == 0 else "",
                          "cuenta": m["cuenta"], "nombre": m["nombre"],
                          "debe": m["debe"] or None, "haber": m["haber"] or None})
    _tabla(ws, [{"t": "Fecha", "k": "fecha", "w": 12}, {"t": "Nº", "k": "nro", "w": 6},
                {"t": "Código", "k": "cuenta", "w": 11, "align": "center"},
                {"t": "Cuenta", "k": "nombre", "w": 38},
                {"t": "Debe", "k": "debe", "num": True, "w": 16},
                {"t": "Haber", "k": "haber", "num": True, "w": 16}], filas, dec)

    r = reportes.balance_comprobacion(con, desde, hasta)
    ws = _hoja(wb, con, "Sumas y saldos", f"Período {per}")
    _tabla(ws, [
        {"t": "Código", "k": "cuenta", "w": 11, "align": "center"},
        {"t": "Cuenta", "k": "nombre", "w": 40},
        {"t": "Debe", "k": "debe", "num": True, "w": 15},
        {"t": "Haber", "k": "haber", "num": True, "w": 15},
        {"t": "S. Deudor", "k": "saldo_deudor", "num": True, "w": 15,
         "rowf": lambda L, r, r1: f'=IF({L["debe"]}{r}-{L["haber"]}{r}>0,{L["debe"]}{r}-{L["haber"]}{r},0)'},
        {"t": "S. Acreedor", "k": "saldo_acreedor", "num": True, "w": 15,
         "rowf": lambda L, r, r1: f'=IF({L["haber"]}{r}-{L["debe"]}{r}>0,{L["haber"]}{r}-{L["debe"]}{r},0)'},
    ], r["filas"], dec)

    er = reportes.estado_resultados(con, desde, hasta, sin_regularizacion=True)
    ws = _hoja(wb, con, "Resultados", f"Período {per}")
    ingr = [{"c": i["cuenta"], "n": i["nombre"], "v": i["importe"]} for i in er["ingresos"]]
    gast = [{"c": g["cuenta"], "n": g["nombre"], "v": -g["importe"]} for g in er["gastos"]]
    mm = _bloque_estado(ws, con, dec, [("INGRESOS", ingr), ("GASTOS", gast)])
    _linea_resultado(ws, dec, "RESULTADO DEL EJERCICIO",
                     f"=C{mm['INGRESOS']}+C{mm['GASTOS']}", destacado=True)

    res = lf.resumen_iva(con, desde, hasta)
    ws = _hoja(wb, con, "IVA", f"Período {per}")
    mi = _bloque_estado(ws, con, dec, [
        ("DÉBITO FISCAL", [{"c": "", "n": "IVA de ventas", "v": res["debito_fiscal"]}]),
        ("CRÉDITO FISCAL", [{"c": "", "n": "IVA de compras", "v": res["credito_fiscal"]}]),
    ])
    cred_row = mi["CRÉDITO FISCAL"]
    if res.get("prorrateo"):
        cred_row = ws._fila
        _linea_resultado(ws, dec,
                         f"Crédito fiscal deducible (prorrateo {res['prorrateo']['factor']*100:.2f}%)",
                         res["credito_fiscal_deducible"])
    _linea_resultado(ws, dec, "IVA DEL PERÍODO (Débito − Crédito)",
                     f"=C{mi['DÉBITO FISCAL']}-C{cred_row}", destacado=True)
    return _guardar(wb)


def declaracion_iva(con, desde=None, hasta=None) -> bytes:
    """Documentación para Marangatú: libro de ventas, de compras y formulario 120."""
    periodo = (desde or date.today().isoformat())[:7]
    dec = config.get_int(con, "moneda_decimales", 2)
    d = mg.declaracion_mensual(con, periodo)
    wb = Workbook()

    _TC = {mg.TIPO_COMPROBANTE["FAC"]: "Factura", mg.TIPO_COMPROBANTE["NC"]: "N. Crédito",
           mg.TIPO_COMPROBANTE["ND"]: "N. Débito", mg.TIPO_COMPROBANTE["AUTOFACTURA"]: "Autofactura",
           mg.TIPO_COMPROBANTE["DESPACHO_IMPORTACION"]: "Despacho imp."}
    cols = [
        {"t": "Fecha", "k": "fecha", "w": 12},
        {"t": "Comprobante", "v": lambda r: _TC.get(r["tipo_comprobante"], r["tipo_comprobante"]),
         "w": 11, "align": "center"},
        {"t": "Timbrado", "k": "timbrado", "w": 12, "align": "center"},
        {"t": "Nº comprobante", "k": "numero_comprobante", "w": 20, "align": "center"},
        {"t": "RUC", "v": lambda r: r["identificacion"] + ("-" + r["dv"] if r["dv"] else ""),
         "w": 14, "align": "center"},
        {"t": "Nombre / Razón social", "k": "nombre", "w": 32},
        {"t": "Cond.", "v": lambda r: "Contado" if r["condicion"] == 1 else "Crédito",
         "w": 9, "align": "center"},
        {"t": "Grav. 10%", "k": "gravado_10", "num": True, "w": 14},
        {"t": "IVA 10%", "k": "iva_10", "num": True, "w": 13},
        {"t": "Grav. 5%", "k": "gravado_5", "num": True, "w": 13},
        {"t": "IVA 5%", "k": "iva_5", "num": True, "w": 12},
        {"t": "Exentas", "k": "exento", "num": True, "w": 13},
        {"t": "Exportación", "k": "exportacion", "num": True, "w": 14},
        {"t": "Total", "k": "total", "num": True, "w": 15,
         "rowf": lambda L, r, r1: f"=SUM({L['gravado_10']}{r}:{L['exportacion']}{r})"},
    ]
    for tit, lib in (("Libro Ventas", d["libro_ventas"]), ("Libro Compras", d["libro_compras"])):
        ws = _hoja(wb, con, tit, f"Período {periodo}", primero=tit.endswith("Ventas"))
        _tabla(ws, cols, lib["filas"], dec)

    f = d["formulario_120"]
    ws = _hoja(wb, con, "Formulario 120", f"IVA general · período {periodo}")
    ivat = lambda mk, ri, rf: f"=C{ri+1}+C{ri+3}"   # IVA 10% (fila 2) + IVA 5% (fila 4)
    m = _bloque_estado(ws, con, dec, [
        ("TOTAL DÉBITO FISCAL", [
            {"c": "", "n": "Ventas gravadas 10%", "v": f["ventas_gravadas_10"]},
            {"c": "", "n": "Débito fiscal 10%", "v": f["debito_10"]},
            {"c": "", "n": "Ventas gravadas 5%", "v": f["ventas_gravadas_5"]},
            {"c": "", "n": "Débito fiscal 5%", "v": f["debito_5"]},
            {"c": "", "n": "Ventas exentas", "v": f["ventas_exentas"]},
        ], ivat),
        ("TOTAL CRÉDITO FISCAL", [
            {"c": "", "n": "Compras gravadas 10%", "v": f["compras_gravadas_10"]},
            {"c": "", "n": "Crédito fiscal 10%", "v": f["credito_10"]},
            {"c": "", "n": "Compras gravadas 5%", "v": f["compras_gravadas_5"]},
            {"c": "", "n": "Crédito fiscal 5%", "v": f["credito_5"]},
            {"c": "", "n": "Compras exentas", "v": f["compras_exentas"]},
        ], ivat),
    ])
    dr, cr = m["TOTAL DÉBITO FISCAL"], m["TOTAL CRÉDITO FISCAL"]
    # el crédito realmente deducible (Ley 6380 art. 87/88): si hay prorrateo, es
    # MENOR al crudo que suma la sección de arriba — se agrega como su propia
    # fila y el RESULTADO final resta esa fila, no el crudo
    cred_row = cr
    if f.get("prorrateo"):
        cred_row = ws._fila
        _linea_resultado(ws, dec,
                         f"Crédito fiscal deducible (prorrateo {f['prorrateo']['factor']*100:.2f}%)",
                         f["credito_fiscal_deducible"])
    if f["saldo_favor_anterior"]:
        origen = f.get("saldo_favor_anterior_origen")
        etq = "Saldo a favor del período anterior"
        if origen and origen != "MANUAL":
            etq += f" ({origen.lower().replace('_', ' ')})"
        _linea_resultado(ws, dec, etq, f["saldo_favor_anterior"])
    sfa = f["saldo_favor_anterior"] or 0
    _linea_resultado(ws, dec, f"RESULTADO — {f['resultado']}",
                     f"=C{dr}-C{cred_row}-{sfa}", destacado=True)
    return _guardar(wb)


def libro_sueldos(con, desde=None, hasta=None) -> bytes:
    from . import nomina
    dec = config.get_int(con, "moneda_decimales", 2)
    periodo = (desde or date.today().isoformat())[:7]
    ls = nomina.libro_sueldos(con, periodo)
    ips = nomina.planilla_ips(con, periodo)
    wb = Workbook()
    ws = _hoja(wb, con, "Libro de Sueldos", f"Período {periodo}", primero=True)
    _tabla(ws, [
        {"t": "CI", "k": "ci", "w": 14, "align": "center"},
        {"t": "Empleado", "k": "nombre", "w": 34},
        {"t": "Cargo", "k": "cargo", "w": 22},
        {"t": "Días", "k": "dias_trabajados", "num": True, "w": 8, "fmt": "0"},
        {"t": "Devengado", "k": "total_devengado", "num": True, "w": 16},
        {"t": "Deducciones", "k": "total_deducciones", "num": True, "w": 16},
        {"t": "Líquido a cobrar", "k": "liquido", "num": True, "w": 17,
         "rowf": lambda L, r, r1: f"={L['total_devengado']}{r}-{L['total_deducciones']}{r}"},
        {"t": "Aporte patronal", "k": "aporte_patronal", "num": True, "w": 16},
    ], ls["empleados"], dec)

    ws = _hoja(wb, con, "Planilla IPS", f"Período {periodo}")
    info = _tabla(ws, [
        {"t": "CI", "k": "ci", "w": 14, "align": "center"},
        {"t": "Empleado", "k": "nombre", "w": 34},
        {"t": "Base imponible", "k": "base_imponible", "num": True, "w": 18},
        {"t": "Aporte obrero 9%", "k": "aporte_obrero", "num": True, "w": 16,
         "rowf": lambda L, r, r1: f"=ROUND({L['base_imponible']}{r}*0.09,0)"},
        {"t": "Aporte patronal 16,5%", "k": "aporte_patronal", "num": True, "w": 18,
         "rowf": lambda L, r, r1: f"=ROUND({L['base_imponible']}{r}*0.165,0)"},
    ], ips["empleados"], dec)
    L = info["letras"]
    _fila_control(ws, dec, f"={L['aporte_obrero']}{info['tot']}+{L['aporte_patronal']}{info['tot']}",
                  "TOTAL A INGRESAR AL IPS (obrero + patronal)", ncols=5)
    return _guardar(wb)


def libro_activos(con, desde=None, hasta=None) -> bytes:
    from . import activos as _ac
    dec = config.get_int(con, "moneda_decimales", 2)
    lib = _ac.libro_activos(con, hasta)
    wb = Workbook()
    ws = _hoja(wb, con, "Libro de Bienes de Uso", f"Valores al {lib['fecha']}", primero=True)
    _tabla(ws, [
        {"t": "Nº", "k": "id", "w": 6, "align": "center"},
        {"t": "Bien", "k": "nombre", "w": 34},
        {"t": "Categoría", "k": "categoria", "w": 18},
        {"t": "Alta", "k": "fecha_alta", "w": 12},
        {"t": "Estado", "k": "estado", "w": 10},
        {"t": "Método", "k": "metodo", "w": 18},
        {"t": "Valor de origen", "k": "valor_origen", "num": True, "w": 17},
        {"t": "Depreciación acum.", "k": "depreciacion_acumulada", "num": True, "w": 18},
        {"t": "Valor neto", "k": "valor_neto", "num": True, "w": 16,
         "rowf": lambda L, r, r1: f"={L['valor_origen']}{r}-{L['depreciacion_acumulada']}{r}"},
    ], lib["activos"], dec)
    return _guardar(wb)


def flujo_caja(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    fc = lf.flujo_caja(con, desde, hasta)
    wb = Workbook()
    ws = _hoja(wb, con, "Flujo de Caja", f"Período {fc['desde']} a {fc['hasta']}", primero=True)
    filas = ([{"cat": k, "tipo": "Entrada", "monto": v} for k, v in sorted(fc["entradas"].items())] +
             [{"cat": k, "tipo": "Salida", "monto": -v} for k, v in sorted(fc["salidas"].items())])
    info = _tabla(ws, [
        {"t": "Categoría", "k": "cat", "w": 30},
        {"t": "Tipo", "k": "tipo", "w": 12, "align": "center"},
        {"t": "Monto", "k": "monto", "num": True, "w": 20},
    ], filas, dec)
    L, t = info["letras"], info["tot"]
    _linea_resultado_flujo(ws, dec, "Saldo inicial de tesorería", fc["saldo_inicial"])
    _linea_resultado_flujo(ws, dec, "Flujo neto del período", f"={L['monto']}{t}")
    _linea_resultado_flujo(ws, dec, "SALDO FINAL DE TESORERÍA",
                           f"=C{ws._fila-2}+C{ws._fila-1}", destacado=True)
    return _guardar(wb)


def _linea_resultado_flujo(ws, dec, etq, val, destacado=False):
    r = ws._fila
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
    e = ws.cell(r, 1, etq); e.alignment = _IZQ
    e.font = Font(bold=True, size=(10 if destacado else 9), color=_AZUL)
    c = ws.cell(r, 3, val); c.number_format = _num_fmt(dec); c.alignment = _DER
    c.font = Font(bold=True, size=(10 if destacado else 9))
    for col in (1, 2, 3):
        ws.cell(r, col).fill = _TOT_FILL if destacado else _SUB_FILL
        ws.cell(r, col).border = Border(top=Side("double" if destacado else "thin", color=_AZUL),
                                        left=_MED if col == 1 else _THIN,
                                        right=_MED if col == 3 else _THIN, bottom=_THIN)
    ws._fila = r + 1


def cartera_aging(con, desde=None, hasta=None) -> bytes:
    from . import cartera
    dec = config.get_int(con, "moneda_decimales", 2)
    wb = Workbook()
    cols = [
        {"t": "Tercero", "k": "tercero", "w": 34},
        {"t": "Al corriente", "k": "Al corriente", "num": True, "w": 15},
        {"t": "1-30 días", "k": "1-30", "num": True, "w": 13},
        {"t": "31-60 días", "k": "31-60", "num": True, "w": 13},
        {"t": "61-90 días", "k": "61-90", "num": True, "w": 13},
        {"t": "+90 días", "k": "+90", "num": True, "w": 13},
        {"t": "Total", "k": "total", "num": True, "w": 16,
         "rowf": lambda L, r, r1: f"=SUM({L['Al corriente']}{r}:{L['+90']}{r})"},
    ]
    for sentido, tit in (("COBRAR", "Antigüedad Por Cobrar"), ("PAGAR", "Antigüedad Por Pagar")):
        ag = cartera.aging(con, sentido, hasta)
        ws = _hoja(wb, con, tit, f"Saldos al {ag['fecha']}", primero=(sentido == "COBRAR"))
        _tabla(ws, cols, ag["filas"], dec)
    return _guardar(wb)


def inventario_valoracion(con, desde=None, hasta=None) -> bytes:
    from . import inventario
    dec = config.get_int(con, "moneda_decimales", 2)
    val = inventario.valoracion(con, a_fecha=hasta)
    wb = Workbook()
    ws = _hoja(wb, con, "Valoración de Existencias", f"Al {val['fecha']}", primero=True)
    _tabla(ws, [
        {"t": "SKU", "k": "sku", "w": 14, "align": "center"},
        {"t": "Producto", "k": "nombre", "w": 34},
        {"t": "Método", "k": "metodo", "w": 12, "align": "center"},
        {"t": "Cantidad", "k": "cantidad", "num": True, "w": 12, "fmt": "#,##0.####"},
        {"t": "Coste medio", "k": "coste_medio", "num": True, "w": 15, "fmt": "#,##0.####"},
        {"t": "Valor", "k": "valor", "num": True, "w": 18,
         "rowf": lambda L, r, r1: f"={L['cantidad']}{r}*{L['coste_medio']}{r}"},
    ], val["productos"], dec, sumar=["valor"])
    return _guardar(wb)


def libro_retenciones(con, desde=None, hasta=None) -> bytes:
    from . import retenciones as _r
    dec = config.get_int(con, "moneda_decimales", 2)
    periodo = (desde or date.today().isoformat())[:7]
    wb = Workbook()
    cols = [
        {"t": "Fecha", "k": "fecha", "w": 12},
        {"t": "Tipo", "k": "tipo", "w": 9, "align": "center"},
        {"t": "Comprobante", "k": "numero", "w": 18, "align": "center"},
        {"t": "Timbrado", "k": "timbrado", "w": 12, "align": "center"},
        {"t": "RUC / CI", "k": "nif", "w": 14, "align": "center"},
        {"t": "Tercero", "k": "tercero", "w": 34},
        {"t": "Base", "k": "base", "num": True, "w": 16},
        {"t": "Tasa", "k": "tasa", "num": True, "w": 9, "fmt": "0.00%"},
        {"t": "Retenido", "k": "importe", "num": True, "w": 16},
    ]
    for sentido, tit in (("PRACTICADA", "Retenciones Practicadas"),
                         ("SUFRIDA", "Retenciones Sufridas")):
        lib = _r.libro(con, periodo, sentido)
        ws = _hoja(wb, con, tit, f"Período {periodo}", primero=(sentido == "PRACTICADA"))
        _tabla(ws, cols, [f for f in lib["filas"] if f["estado"] == "REGISTRADA"],
               dec, sumar=["importe"])
    return _guardar(wb)


def resultado_centros(con, desde=None, hasta=None) -> bytes:
    from . import centros
    dec = config.get_int(con, "moneda_decimales", 2)
    rc = centros.resultado_por_centro(con, desde, hasta)
    wb = Workbook()
    ws = _hoja(wb, con, "Resultado por Centro de Costo",
               f"Período {rc['desde']} a {rc['hasta']}", primero=True)
    _tabla(ws, [
        {"t": "Centro", "k": "centro", "w": 16, "align": "center"},
        {"t": "Nombre", "k": "nombre", "w": 34},
        {"t": "Ingresos", "k": "ingresos", "num": True, "w": 18},
        {"t": "Gastos", "k": "gastos", "num": True, "w": 18},
        {"t": "Resultado", "k": "resultado", "num": True, "w": 18,
         "rowf": lambda L, r, r1: f"={L['ingresos']}{r}-{L['gastos']}{r}"},
    ], rc["centros"], dec)
    return _guardar(wb)


def comparativo_centros(con, desde=None, hasta=None) -> bytes:
    """Real vs. presupuesto (acumulado del año hasta el mes de `hasta`) y la
    sábana mensual por centro."""
    from datetime import date as _date
    from . import centros
    dec = config.get_int(con, "moneda_decimales", 2)
    ref = hasta or desde or _date.today().isoformat()
    anio, mes = int(ref[:4]), int(ref[5:7]) if hasta else 12
    cp = centros.comparativo(con, anio, mes)
    filas = [{"centro": c["centro"], "nombre": c["nombre"],
              "ing_r": c["ingresos"]["real"], "ing_p": c["ingresos"]["presupuesto"],
              "gas_r": c["gastos"]["real"], "gas_p": c["gastos"]["presupuesto"],
              "res_r": c["resultado"]["real"], "res_p": c["resultado"]["presupuesto"]}
             for c in cp["centros"]]
    wb = Workbook()
    ws = _hoja(wb, con, "Real vs Presupuesto",
               f"Acumulado {cp['desde']} a {cp['hasta']}", primero=True)
    _tabla(ws, [
        {"t": "Centro", "k": "centro", "w": 14, "align": "center"},
        {"t": "Nombre", "k": "nombre", "w": 28},
        {"t": "Ingresos real", "k": "ing_r", "num": True, "w": 16},
        {"t": "Ingresos ppto.", "k": "ing_p", "num": True, "w": 16},
        {"t": "Gastos real", "k": "gas_r", "num": True, "w": 16},
        {"t": "Gastos ppto.", "k": "gas_p", "num": True, "w": 16},
        {"t": "Desvío gastos", "k": "gas_d", "num": True, "w": 16,
         "rowf": lambda L, r, r1: f"={L['gas_r']}{r}-{L['gas_p']}{r}"},
        {"t": "Resultado real", "k": "res_r", "num": True, "w": 16,
         "rowf": lambda L, r, r1: f"={L['ing_r']}{r}-{L['gas_r']}{r}"},
        {"t": "Resultado ppto.", "k": "res_p", "num": True, "w": 16,
         "rowf": lambda L, r, r1: f"={L['ing_p']}{r}-{L['gas_p']}{r}"},
    ], filas, dec)
    rm = centros.resultado_mensual(con, anio)
    ws = _hoja(wb, con, "Resultado mensual", f"Año {anio}")
    nombres_mes = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
    cols = [{"t": "Centro", "k": "centro", "w": 14, "align": "center"},
            {"t": "Nombre", "k": "nombre", "w": 26}]
    cols += [{"t": nombres_mes[i], "k": f"m{i}", "num": True, "w": 13} for i in range(12)]
    cols.append({"t": "Total", "k": "total", "num": True, "w": 15,
                 "rowf": lambda L, r, r1: f"=SUM({L['m0']}{r}:{L['m11']}{r})"})
    _tabla(ws, cols, [{"centro": f["centro"], "nombre": f["nombre"], "total": f["total"],
                       **{f"m{i}": v for i, v in enumerate(f["meses"])}}
                      for f in rm["centros"]], dec)
    return _guardar(wb)


# ------------------------------------------------- EEFF para la DNIT (Form. 158)
def _ejercicio(desde, hasta):
    """(desde, hasta) del ejercicio: si no se indican, el año calendario en curso."""
    h = hasta or date.today().isoformat()
    d = desde or f"{h[:4]}-01-01"
    return d, h


def eeff_dnit(con, desde=None, hasta=None) -> bytes:
    """Planilla de Estados Financieros para adjuntar al Formulario 158
    (obligación 948), con la estructura de la RG SET 49/2014 y las notas que
    pide la RG DNIT 49/2026 (Manual Maestro v3, D2):

    Balance General · Estado de Resultados · Flujo de Efectivo · Variación del
    Patrimonio Neto · Cuadro de Revalúo y Depreciación · Notas.

    Los códigos de cuenta van en la numeración paraguaya (plan_py). El archivo
    se baja como <RUC sin DV>EF.xlsx. La DNIT publica una planilla modelo: antes
    de presentar, conviene comparar el orden de los rubros con la del año.
    """
    from . import activos as _ac, plan_py
    dec = config.get_int(con, "moneda_decimales", 2)
    d, h = _ejercicio(desde, hasta)
    py = plan_py.equivalencias(con)
    wb = Workbook()

    # 1) Balance General, agrupado por subgrupo paraguayo
    bg = reportes.balance_general(con, h)
    ws = _hoja(wb, con, "Balance General", f"Al {h} · RG 49/2014", primero=True)

    def _grupo(filas, subs):
        out = []
        for sub in subs:
            items = [{"c": py.get(f["cuenta"], ""), "n": f["nombre"], "v": f["importe"]}
                     for f in filas if py.get(f["cuenta"], "").startswith(sub)]
            out.append((f"{sub} {plan_py.SUBGRUPOS[sub].upper()}",
                        sorted(items, key=lambda x: x["c"])))
        return out

    act = _grupo(bg["activo"], ("1.1", "1.2"))
    pas = _grupo(bg["pasivo"], ("2.1", "2.2"))
    pat_items = [{"c": py.get(f["cuenta"], ""), "n": f["nombre"], "v": f["importe"]}
                 for f in bg["patrimonio"]]
    pat_items.append({"c": "3.1", "n": "Resultado del ejercicio", "v": bg["resultado_ejercicio"]})
    m = _bloque_estado(ws, con, dec, act + pas + [("3.1 PATRIMONIO NETO", pat_items)])
    act_t = "+".join(f"C{m[t]}" for t, _ in act)
    pas_t = "+".join(f"C{m[t]}" for t, _ in pas)
    _linea_resultado(ws, dec, "TOTAL ACTIVO", f"={act_t}", destacado=True)
    _linea_resultado(ws, dec, "TOTAL PASIVO + PATRIMONIO NETO",
                     f"={pas_t}+C{m['3.1 PATRIMONIO NETO']}", destacado=True)
    _linea_resultado(ws, dec, "COMPROBACIÓN (ACTIVO − PASIVO − PATRIMONIO = 0)",
                     f"={act_t}-({pas_t})-C{m['3.1 PATRIMONIO NETO']}", check=True)

    # 2) Estado de Resultados
    er = reportes.estado_resultados(con, d, h, sin_regularizacion=True)
    ws = _hoja(wb, con, "Estado de Resultados", f"Ejercicio {d} a {h}")

    def _er(filas, sub):
        return sorted([{"c": py.get(f["cuenta"], ""), "n": f["nombre"], "v": f["importe"]}
                       for f in filas if py.get(f["cuenta"], "").startswith(sub)],
                      key=lambda x: x["c"])

    secs = [("4.1 INGRESOS OPERATIVOS", _er(er["ingresos"], "4.1")),
            ("5.1 COSTO DE VENTAS", _er(er["gastos"], "5.1")),
            ("5.2 GASTOS OPERATIVOS", _er(er["gastos"], "5.2")),
            ("4.2 OTROS INGRESOS", _er(er["ingresos"], "4.2")),
            ("5.3 OTROS EGRESOS", _er(er["gastos"], "5.3"))]
    m = _bloque_estado(ws, con, dec, secs)
    bruto = f"=C{m['4.1 INGRESOS OPERATIVOS']}-C{m['5.1 COSTO DE VENTAS']}"
    _linea_resultado(ws, dec, "UTILIDAD BRUTA", bruto)
    oper = bruto + f"-C{m['5.2 GASTOS OPERATIVOS']}"
    _linea_resultado(ws, dec, "RESULTADO OPERATIVO", oper)
    _linea_resultado(ws, dec, "RESULTADO DEL EJERCICIO (antes del IRE)",
                     oper + f"+C{m['4.2 OTROS INGRESOS']}-C{m['5.3 OTROS EGRESOS']}",
                     destacado=True)

    # 3) Flujo de Efectivo (método indirecto)
    fe_ = reportes.flujo_efectivo(con, d, h)
    ws = _hoja(wb, con, "Flujo de Efectivo", f"Ejercicio {d} a {h} · método indirecto")
    op, inv, fin = fe_["operativo"], fe_["inversion"], fe_["financiacion"]
    _bloque_estado(ws, con, dec, [
        ("ACTIVIDADES OPERATIVAS", [
            {"n": "Resultado del ejercicio", "v": op["resultado_neto"]},
            {"n": "Depreciaciones (no implican salida de caja)", "v": op["depreciacion"]},
            {"n": "Variación del capital de trabajo", "v": op["variacion_capital_trabajo"]}]),
        ("ACTIVIDADES DE INVERSIÓN", [
            {"n": "Compras de bienes de uso", "v": -inv["compras_activo_fijo"]}]),
        ("ACTIVIDADES DE FINANCIACIÓN", [
            {"n": "Variación de deudas financieras", "v": fin["variacion_deuda_financiera"]},
            {"n": "Aportes / retiros de capital", "v": fin["variacion_capital"]}]),
    ])
    _linea_resultado_flujo(ws, dec, "VARIACIÓN NETA DEL EFECTIVO", fe_["flujo_neto_periodo"],
                           destacado=True)
    _linea_resultado_flujo(ws, dec, "Variación real de caja y bancos (control)",
                           fe_["variacion_caja_real"])

    # 4) Variación del Patrimonio Neto
    ep = reportes.estado_patrimonio(con, d, h)
    ws = _hoja(wb, con, "Variación del PN", f"Ejercicio {d} a {h}")
    _tabla(ws, [
        {"t": "Componente", "k": "componente", "w": 34},
        {"t": "Saldo inicial", "k": "saldo_inicial", "num": True, "w": 18},
        {"t": "Movimientos", "k": "movimiento_periodo", "num": True, "w": 18},
        {"t": "Saldo final", "k": "saldo_final", "num": True, "w": 18,
         "rowf": lambda L, r, r1: f"={L['saldo_inicial']}{r}+{L['movimiento_periodo']}{r}"},
    ], ep["componentes"], dec)

    # 5) Cuadro de Revalúo y Depreciación
    lib = _ac.libro_activos(con, h)
    ws = _hoja(wb, con, "Revalúo y Depreciación", f"Bienes de uso al {lib['fecha']}")
    _tabla(ws, [
        {"t": "Nº", "k": "id", "w": 6, "align": "center"},
        {"t": "Bien", "k": "nombre", "w": 32},
        {"t": "Categoría", "k": "categoria", "w": 16},
        {"t": "Alta", "k": "fecha_alta", "w": 12},
        {"t": "Vida útil (meses)", "k": "vida_util_meses", "num": True, "w": 12, "fmt": "0"},
        {"t": "Valor de origen", "k": "valor_origen", "num": True, "w": 17},
        {"t": "Revalúo", "k": "revaluo", "num": True, "w": 14},
        {"t": "Depreciación acum.", "k": "depreciacion_acumulada", "num": True, "w": 18},
        {"t": "Valor neto", "k": "valor_neto", "num": True, "w": 16,
         "rowf": lambda L, r, r1: (f"={L['valor_origen']}{r}+{L['revaluo']}{r}"
                                   f"-{L['depreciacion_acumulada']}{r}")},
    ], [{**a, "revaluo": 0} for a in lib["activos"]], dec)

    # 6) Notas (RG DNIT 49/2026: composición y destino de utilidades)
    ws = _hoja(wb, con, "Notas", f"Notas a los Estados Financieros · ejercicio {d} a {h}")
    acum = next((c for c in ep["componentes"] if c["componente"] == "Resultados acumulados"), None)

    def _g(x):
        return f"{x or 0:,.0f}".replace(",", ".")

    notas = [
        ("Nota 1 — Información general",
         "Razón social, RUC, actividad principal y fecha de cierre del ejercicio."),
        ("Nota 2 — Bases de preparación",
         "Normas de Información Financiera vigentes en Paraguay (RT 1/2018 del CCP: NIIF "
         "completas o NIIF para las PYMES) y normas tributarias (Ley 6380/2019)."),
        ("Nota 3 — Políticas contables",
         "Moneda: guaraníes. Inventarios: costo promedio ponderado / PEPS. Bienes de uso: "
         "costo, depreciación lineal según la vida útil del Decreto 3182/2019."),
        ("Nota 4 — Composición y destino de utilidades y resultados acumulados (RG DNIT 49/2026)",
         f"Resultados acumulados al inicio: {_g(acum and acum['saldo_inicial'])} · al cierre: "
         f"{_g(acum and acum['saldo_final'])}. Resultado del ejercicio: "
         f"{_g(ep['resultado_periodo'])}. Detallar por ejercicio de origen: distribuido (fecha, "
         "acta, IDU retenido), capitalizado, reserva legal (5 % hasta el 20 % del capital), "
         "reservas facultativas y lo que queda a disposición de la asamblea."),
        ("Nota 5 — Hechos posteriores al cierre", "Completar si corresponde."),
    ]
    r0 = r = ws._fila
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 90
    for t, txt in notas:
        a = ws.cell(r, 1, t)
        a.font = Font(bold=True, size=10, color=_AZUL)
        a.alignment = _IZQ
        ws.cell(r, 2, txt).alignment = _IZQ
        ws.row_dimensions[r].height = 48
        r += 1
    _recuadro(ws, r0, 1, r - 1, 2)
    return _guardar(wb)


def nombre_archivo_eeff(con) -> str:
    """<RUC sin DV>EF, como pide la DNIT para la planilla del Form. 158."""
    ruc = (config.get(con, "fe_ruc", "") or "").split("-")[0].strip()
    return f"{ruc or 'RUC'}EF"


# ------------------------------------------------- MTESS: comunicación mensual (REOP)
def reop_mensual(con, desde=None, hasta=None) -> bytes:
    """Comunicación mensual de liquidación de salarios al MTESS (REOP, Res. MTESS
    462/2026 — Manual Maestro v3, D3): un renglón por trabajador con lo
    liquidado en el mes. Sirve de base para cargar/confirmar el mes en el REOP y
    arma el Libro de Información Laboral del año."""
    dec = config.get_int(con, "moneda_decimales", 2)
    periodo = (desde or date.today().isoformat())[:7]
    filas = []
    for n in con.execute(
            "SELECT n.id, n.dias_trabajados, n.total_devengado, n.liquido, "
            "e.ci, e.nombre, e.cargo, e.fecha_ingreso, e.forma_pago "
            "FROM nomina n JOIN empleado e ON e.id = n.empleado_id "
            "WHERE n.periodo = ? AND n.tipo = 'MENSUAL' AND n.estado != 'ANULADA' "
            "ORDER BY e.nombre", (periodo,)).fetchall():
        lin = {r["codigo"]: r["importe"] for r in con.execute(
            "SELECT codigo, SUM(importe) AS importe FROM nomina_linea WHERE nomina_id = ? "
            "GROUP BY codigo", (n["id"],)).fetchall()}
        filas.append({
            "ci": n["ci"], "nombre": n["nombre"], "cargo": n["cargo"],
            "fecha_ingreso": n["fecha_ingreso"], "forma_pago": n["forma_pago"],
            "dias": n["dias_trabajados"],
            "salario": lin.get("SAL", 0),
            "horas_extra": sum(lin.get(k, 0) for k in ("HED", "HEN", "FER")),
            "otros": sum(lin.get(k, 0) for k in ("COM", "GRA", "OTD", "BFA")),
            "total_devengado": n["total_devengado"],
            "ips_obrero": lin.get("IPS-O", 0),
            "liquido": n["liquido"],
        })
    wb = Workbook()
    ws = _hoja(wb, con, "REOP mensual",
               f"Comunicación de liquidación de salarios · período {periodo} · Res. MTESS 462/2026",
               primero=True)
    _tabla(ws, [
        {"t": "CI", "k": "ci", "w": 13, "align": "center"},
        {"t": "Trabajador", "k": "nombre", "w": 30},
        {"t": "Cargo", "k": "cargo", "w": 18},
        {"t": "Ingreso", "k": "fecha_ingreso", "w": 12},
        {"t": "Forma de pago", "k": "forma_pago", "w": 14},
        {"t": "Días", "k": "dias", "num": True, "w": 7, "fmt": "0"},
        {"t": "Salario", "k": "salario", "num": True, "w": 15},
        {"t": "Horas extra", "k": "horas_extra", "num": True, "w": 14},
        {"t": "Otros devengos", "k": "otros", "num": True, "w": 15},
        {"t": "Total devengado", "k": "total_devengado", "num": True, "w": 16},
        {"t": "IPS obrero", "k": "ips_obrero", "num": True, "w": 14},
        {"t": "Líquido", "k": "liquido", "num": True, "w": 15},
    ], filas, dec)
    return _guardar(wb)


DISPONIBLES = {
    "plan-cuentas": (plan_cuentas, "Plan de Cuentas"),
    "libro-diario": (libro_diario, "Libro Diario"),
    "declaracion-iva": (declaracion_iva, "Declaración IVA (Marangatú)"),
    "libro-mayor": (libro_mayor, "Libro Mayor"),
    "sumas-y-saldos": (sumas_y_saldos, "Balance de Sumas y Saldos"),
    "estados-financieros": (estados_financieros, "Estados Financieros"),
    "libro-iva": (libro_iva, "Libro IVA"),
    "cierre-mensual": (cierre_mensual, "Cierre mensual (todo)"),
    "libro-sueldos": (libro_sueldos, "Libro de Sueldos + Planilla IPS"),
    "libro-activos": (libro_activos, "Libro de Bienes de Uso"),
    "flujo-caja": (flujo_caja, "Flujo de Caja"),
    "cartera-aging": (cartera_aging, "Antigüedad de Saldos (cartera)"),
    "inventario-valoracion": (inventario_valoracion, "Valoración de Existencias"),
    "resultado-centros": (resultado_centros, "Resultado por Centro de Costo"),
    "comparativo-centros": (comparativo_centros, "Centros de costo: real vs. presupuesto"),
    "libro-retenciones": (libro_retenciones, "Libro de Retenciones"),
    "eeff-dnit": (eeff_dnit, "Estados Financieros para la DNIT (Form. 158)"),
    "reop-mensual": (reop_mensual, "MTESS — comunicación mensual de salarios (REOP)"),
}
