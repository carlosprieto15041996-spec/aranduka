"""Papeles de trabajo del Manual Maestro D3.

1. **Libro de Información Laboral** (Res. MTESS 462/2026, Decreto 1989/2024):
   el MTESS lo genera en el Sistema REOP a partir de la comunicación mensual de
   liquidación de salarios, y el empleador lo confirma mes a mes o todo junto
   hasta el último día hábil de marzo del año siguiente (art. 6). Aranduka no se
   conecta al REOP: esta planilla junta, por mes y por trabajador, lo que se
   comunicó (o se tiene que comunicar) para controlar el libro antes de
   confirmarlo y detectar meses sin liquidar (art. 8: la multa es por no tener
   los 12 meses comunicados).
   El detalle exacto de columnas del Anexo II no se pudo leer: los datos son los
   del art. 14 del Decreto 1989/2024 (identificación, relación laboral, jornada,
   remuneraciones, horas extra, vacaciones y aguinaldo).

2. **Anexo de egresos del IRP-RSP** (Form. 515, RG 69/2020): la RG no trae una
   tabla de códigos de egresos; ordena los gastos deducibles por artículo
   (esparcimiento art. 17, movilidad art. 18, seguros art. 19, medicina prepaga
   art. 20, vivienda arts. 21-25) y exige comprobantes del art. 27. La planilla
   propone una categoría por comprobante (editable) y la resume con SUMIF, y
   marca los comprobantes que no cumplen lo mínimo (RUC y número del documento).
"""
from __future__ import annotations

import re
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Font

from . import config
from .export_excel import _guardar, _hoja, _tabla

_MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
          "Setiembre", "Octubre", "Noviembre", "Diciembre"]
_FALTA = "[completar]"


def _anio(desde, hasta) -> int:
    return int((desde or hasta or date.today().isoformat())[:4])


def _fin_mes(anio: int, mes: int) -> str:
    sig = date(anio + (mes == 12), mes % 12 + 1, 1)
    return date.fromordinal(sig.toordinal() - 1).isoformat()


def _nota(ws, texto):
    c = ws.cell(ws._fila, 1, texto)
    c.font = Font(italic=True, size=8, color="7A8699")
    ws._fila += 1


# ======================================================== MTESS · Libro laboral
def _empleados_del_mes(con, anio, mes, egresos):
    ini, fin = f"{anio}-{mes:02d}-01", _fin_mes(anio, mes)
    out = []
    for e in con.execute("SELECT * FROM empleado ORDER BY nombre"):
        if e["fecha_ingreso"] and e["fecha_ingreso"] > fin:
            continue
        eg = egresos.get(e["id"])
        if eg and eg < ini:
            continue
        if not e["fecha_ingreso"] and not e["activo"]:
            continue
        out.append(e)
    return out


def libro_informacion_laboral(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    anio = _anio(desde, hasta)
    egresos = {r["empleado_id"]: r["fecha_egreso"] for r in con.execute(
        "SELECT empleado_id, MAX(fecha_egreso) AS fecha_egreso FROM liquidacion GROUP BY empleado_id")}
    wb = Workbook()

    # --- carátula (encabezado del Anexo II)
    ws = _hoja(wb, con, "Carátula", f"Libro de Información Laboral · ejercicio {anio}", primero=True)
    ruc = f"{config.get(con, 'fe_ruc', '')}-{config.get(con, 'fe_dv', '')}"
    _tabla(ws, [{"t": "Dato", "k": "d", "w": 30}, {"t": "Valor", "k": "v", "w": 50}], [
        {"d": "Empleador", "v": config.get(con, "fe_razon_social", "") or _FALTA},
        {"d": "N° patronal (REOP)", "v": config.get(con, "mtess_numero_patronal", "") or _FALTA},
        {"d": "RUC", "v": ruc},
        {"d": "Actividad económica", "v": config.get(con, "fe_actividad_desc", "") or _FALTA},
        {"d": "Domicilio", "v": config.get(con, "fe_direccion", "") or _FALTA},
        {"d": "Representante legal", "v": config.get(con, "representante_legal", "") or _FALTA},
    ], dec, sumar=[])
    _nota(ws, "El libro lo genera el MTESS en el Sistema REOP con la comunicación mensual de "
              "salarios (Res. MTESS 462/2026). Esta planilla sirve para controlarlo antes de confirmarlo.")
    _nota(ws, f"Confirmación: mes a mes, o todo el año hasta el último día hábil de marzo de {anio + 1}. "
              "Una vez confirmado solo se rectifica dentro de los 30 días corridos.")

    # --- detalle mensual por trabajador
    filas, control = [], []
    for mes in range(1, 13):
        per = f"{anio}-{mes:02d}"
        emps = _empleados_del_mes(con, anio, mes, egresos)
        liquidados = 0
        for e in emps:
            n = con.execute("SELECT * FROM nomina WHERE empleado_id = ? AND periodo = ? "
                            "AND estado <> 'ANULADA'", (e["id"], per)).fetchone()
            lin = {}
            if n:
                liquidados += 1
                for l in con.execute("SELECT codigo, cantidad, importe FROM nomina_linea "
                                     "WHERE nomina_id = ?", (n["id"],)):
                    a = lin.setdefault(l["codigo"], [0.0, 0.0])
                    a[0] += l["cantidad"] or 0
                    a[1] += l["importe"]
            vac = con.execute(
                "SELECT COALESCE(SUM(dias), 0) AS d, COALESCE(SUM(importe), 0) AS i FROM vacaciones "
                "WHERE empleado_id = ? AND fecha_pago BETWEEN ? AND ?",
                (e["id"], f"{per}-01", _fin_mes(anio, mes))).fetchone()
            agu = 0.0
            if mes == 12:
                r = con.execute("SELECT total_devengado FROM nomina WHERE empleado_id = ? "
                                "AND periodo = ? AND estado <> 'ANULADA'",
                                (e["id"], f"{anio}-AGUINALDO")).fetchone()
                agu = r["total_devengado"] if r else 0.0

            def imp(*cods):
                return round(sum(lin.get(c, [0, 0])[1] for c in cods), 2)

            def cant(*cods):
                return sum(lin.get(c, [0, 0])[0] for c in cods)
            filas.append({
                "mes": _MESES[mes - 1], "ci": e["ci"] or "", "nombre": e["nombre"],
                "ingreso": e["fecha_ingreso"] or "", "cargo": e["cargo"] or "",
                "dias": n["dias_trabajados"] if n else 0,
                "salario": imp("SAL"), "hs_extra": cant("HED", "HEN", "FER"),
                "imp_extra": imp("HED", "HEN", "FER"),
                "otros": imp("COM", "GRA", "OTD"), "bonif": imp("BFA"),
                "vac_dias": vac["d"], "vac": round(vac["i"], 2), "aguinaldo": round(agu, 2),
                "ips": imp("IPS-O"),
                "estado": "Liquidado" if n else "SIN LIQUIDAR",
            })
        control.append({"mes": _MESES[mes - 1], "trabajadores": len(emps),
                        "liquidados": liquidados,
                        "estado": ("Sin personal" if not emps else
                                   "Completo" if liquidados == len(emps) else
                                   f"Faltan {len(emps) - liquidados}")})

    ws = _hoja(wb, con, "Detalle mensual", f"Por trabajador y mes · {anio}")
    num = {"num": True, "w": 14}
    _tabla(ws, [
        {"t": "Mes", "k": "mes", "w": 11},
        {"t": "CI", "k": "ci", "w": 12, "align": "center"},
        {"t": "Trabajador", "k": "nombre", "w": 30},
        {"t": "Ingreso", "k": "ingreso", "w": 11},
        {"t": "Cargo", "k": "cargo", "w": 16},
        {"t": "Días", "k": "dias", "num": True, "w": 7, "fmt": "0"},
        {"t": "Salario", "k": "salario", **num},
        {"t": "Horas extra", "k": "hs_extra", "num": True, "w": 9, "fmt": "0.#"},
        {"t": "Importe h. extra", "k": "imp_extra", **num},
        {"t": "Comisiones y otros", "k": "otros", **num},
        {"t": "Bonif. familiar", "k": "bonif", **num},
        {"t": "Vacaciones (días)", "k": "vac_dias", "num": True, "w": 9, "fmt": "0"},
        {"t": "Vacaciones", "k": "vac", **num},
        {"t": "Aguinaldo", "k": "aguinaldo", **num},
        {"t": "Total remuneración", "k": "total", **num,
         "rowf": lambda L, r, r1: (f"={L['salario']}{r}+{L['imp_extra']}{r}+{L['otros']}{r}"
                                   f"+{L['bonif']}{r}+{L['vac']}{r}+{L['aguinaldo']}{r}")},
        {"t": "IPS obrero", "k": "ips", **num},
        {"t": "Estado", "k": "estado", "w": 14, "align": "center"},
    ], filas, dec, sumar=["salario", "imp_extra", "otros", "bonif", "vac", "aguinaldo",
                          "total", "ips"])

    ws = _hoja(wb, con, "Control de los 12 meses", f"Comunicación mensual · {anio}")
    _tabla(ws, [
        {"t": "Mes", "k": "mes", "w": 14},
        {"t": "Trabajadores", "k": "trabajadores", "num": True, "w": 14, "fmt": "0"},
        {"t": "Con liquidación", "k": "liquidados", "num": True, "w": 16, "fmt": "0"},
        {"t": "Sin liquidar", "k": "faltan", "num": True, "w": 13, "fmt": "0",
         "rowf": lambda L, r, r1: f"={L['trabajadores']}{r}-{L['liquidados']}{r}"},
        {"t": "Estado", "k": "estado", "w": 18, "align": "center"},
    ], control, dec, sumar=["faltan"])
    _nota(ws, "Res. MTESS 462/2026 art. 8: sin los 12 meses comunicados el libro no se confirma y "
              "la multa es de 10, 20 o 30 jornales mínimos (hasta 30, 31 a 50 o más de 50 trabajadores).")

    ws = _hoja(wb, con, "Altas y bajas", f"Movimientos de personal · {anio}")
    mov = [{"fecha": e["fecha_ingreso"], "tipo": "Alta", "ci": e["ci"] or "",
            "nombre": e["nombre"], "motivo": e["cargo"] or ""}
           for e in con.execute("SELECT * FROM empleado WHERE fecha_ingreso BETWEEN ? AND ?",
                                (f"{anio}-01-01", f"{anio}-12-31"))]
    mov += [{"fecha": r["fecha_egreso"], "tipo": "Baja", "ci": r["ci"] or "",
             "nombre": r["nombre"], "motivo": r["motivo"]}
            for r in con.execute(
                "SELECT l.fecha_egreso, l.motivo, e.ci, e.nombre FROM liquidacion l "
                "JOIN empleado e ON e.id = l.empleado_id WHERE l.fecha_egreso BETWEEN ? AND ?",
                (f"{anio}-01-01", f"{anio}-12-31"))]
    _tabla(ws, [
        {"t": "Fecha", "k": "fecha", "w": 12},
        {"t": "Movimiento", "k": "tipo", "w": 12, "align": "center"},
        {"t": "CI", "k": "ci", "w": 12, "align": "center"},
        {"t": "Trabajador", "k": "nombre", "w": 32},
        {"t": "Cargo / motivo", "k": "motivo", "w": 28},
    ], sorted(mov, key=lambda m: m["fecha"]), dec, sumar=[])
    return _guardar(wb)


# ======================================================== IRP-RSP · egresos
# (categoría, artículo de la RG 69/2020, palabras que la sugieren en la cuenta,
#  el proveedor o la descripción). Es una sugerencia: la columna se edita.
CATEGORIAS_IRP = [
    ("Salud", "RG 69/20 art. 27 (comprobantes)", r"salud|m[eé]dic|farmac|cl[ií]nic|sanatorio|odont|hospital|laborator"),
    ("Medicina prepaga", "RG 69/20 art. 20", r"prepag"),
    ("Educación", "RG 69/20 art. 27 (comprobantes)", r"educa|colegio|escuela|universidad|cuota escolar|librer[ií]a|curso"),
    ("Vivienda", "RG 69/20 arts. 21-25", r"alquiler|vivienda|inmobiliari|construc"),
    ("Seguros", "RG 69/20 art. 19", r"seguro"),
    ("Movilidad", "RG 69/20 art. 18", r"combustible|nafta|transporte|movilidad|peaje|taxi|bolt|uber|flete"),
    ("Esparcimiento", "RG 69/20 art. 17", r"esparcim|hotel|turismo|deport|gimnasio|cine|recrea|mascota|veterin"),
    ("Servicios básicos", "RG 69/20 art. 27 (comprobantes)", r"luz|ande\b|agua|essap|internet|tel[eé]fono|celular|tigo|claro|copaco"),
]
OTRA = ("Otros gastos (revisar)", "a confirmar con el contador", None)


def categoria_irp(*textos: str) -> tuple[str, str]:
    t = " ".join(x for x in textos if x).lower()
    for nombre, art, pat in CATEGORIAS_IRP:
        if re.search(pat, t):
            return nombre, art
    return OTRA[0], OTRA[1]


_RE_NUM = re.compile(r"^\d{3}-\d{3}-\d{7}$")


def anexo_egresos_irp(con, desde=None, hasta=None) -> bytes:
    dec = config.get_int(con, "moneda_decimales", 2)
    anio = _anio(desde, hasta)
    d, h = f"{anio}-01-01", f"{anio}-12-31"
    filas = []
    for f in con.execute(
            "SELECT f.fecha, f.numero, f.timbrado, f.total, f.cuenta, t.nombre AS prov, t.nif, "
            "c.nombre AS cuenta_nombre, "
            "(SELECT MIN(descripcion) FROM factura_item i WHERE i.factura_id = f.id) AS descr "
            "FROM factura f JOIN tercero t ON t.id = f.tercero_id "
            "LEFT JOIN cuenta c ON c.codigo = f.cuenta "
            "WHERE f.tipo = 'COMPRA' AND f.estado = 'REGISTRADA' AND f.fecha BETWEEN ? AND ? "
            "ORDER BY f.fecha, f.id", (d, h)):
        cat, art = categoria_irp(f["cuenta_nombre"], f["prov"], f["descr"])
        obs = []
        if not (f["nif"] or "").strip():
            obs.append("sin RUC/CI del proveedor")
        if not _RE_NUM.match(f["numero"] or ""):
            obs.append("número fuera de formato 001-001-0000001")
        filas.append({"fecha": f["fecha"], "prov": f["prov"], "ruc": f["nif"] or "",
                      "numero": f["numero"], "timbrado": f["timbrado"] or "",
                      "detalle": f["descr"] or f["cuenta_nombre"] or "",
                      "categoria": cat, "articulo": art, "importe": round(f["total"], 2),
                      "obs": "; ".join(obs) or "OK"})
    wb = Workbook()
    ws = _hoja(wb, con, "Egresos por comprobante", f"IRP-RSP (Form. 515) · ejercicio {anio}",
               primero=True)
    info = _tabla(ws, [
        {"t": "Fecha", "k": "fecha", "w": 11},
        {"t": "Proveedor", "k": "prov", "w": 28},
        {"t": "RUC / CI", "k": "ruc", "w": 13, "align": "center"},
        {"t": "Comprobante", "k": "numero", "w": 17, "align": "center"},
        {"t": "Timbrado", "k": "timbrado", "w": 11, "align": "center"},
        {"t": "Detalle", "k": "detalle", "w": 28},
        {"t": "Categoría (editable)", "k": "categoria", "w": 24},
        {"t": "Norma", "k": "articulo", "w": 22},
        {"t": "Importe", "k": "importe", "num": True, "w": 15},
        {"t": "Control del comprobante (art. 27)", "k": "obs", "w": 30},
    ], filas, dec, sumar=["importe"])
    L, r1, r2 = info["letras"], info["r1"], max(info["r2"], info["r1"])
    hoja = "'Egresos por comprobante'"

    ws = _hoja(wb, con, "Resumen por categoría", f"IRP-RSP (Form. 515) · ejercicio {anio}")
    cats = [(c[0], c[1]) for c in CATEGORIAS_IRP] + [(OTRA[0], OTRA[1])]
    rng_cat = f"{hoja}!${L['categoria']}${r1}:${L['categoria']}${r2}"
    rng_imp = f"{hoja}!${L['importe']}${r1}:${L['importe']}${r2}"
    _tabla(ws, [
        {"t": "Categoría", "k": "c", "w": 32},
        {"t": "Norma", "k": "a", "w": 30},
        {"t": "Comprobantes", "k": "n", "num": True, "w": 14, "fmt": "0",
         "rowf": lambda Lr, r, _r1: f"=COUNTIF({rng_cat},A{r})"},
        {"t": "Importe", "k": "i", "num": True, "w": 18,
         "rowf": lambda Lr, r, _r1: f"=SUMIF({rng_cat},A{r},{rng_imp})"},
    ], [{"c": c, "a": a} for c, a in cats], dec)
    _nota(ws, "La categoría es una sugerencia por la cuenta, el proveedor o el detalle; corregila "
              "en la otra hoja y el resumen se recalcula.")
    _nota(ws, "RG 69/2020: los egresos tienen que estar documentados a nombre del contribuyente o "
              "del familiar a cargo declarado (art. 17) con los comprobantes del art. 27. No son "
              "deducibles el esparcimiento o turismo pagado en el exterior ni lo ya cargado como "
              "gasto de otro impuesto (art. 26).")
    _nota(ws, "A confirmar con el contador: la clasificación final que pide el Form. 515.")

    fam = [dict(r) for r in con.execute("SELECT * FROM familiar_cargo ORDER BY nombre")]
    ws = _hoja(wb, con, "Familiares a cargo", f"Declarados para el ejercicio {anio}")
    _tabla(ws, [
        {"t": "Nombre", "k": "nombre", "w": 32},
        {"t": "Parentesco", "k": "parentesco", "w": 16},
        {"t": "CI", "k": "ci", "w": 13, "align": "center"},
        {"t": "Nacimiento", "k": "nacimiento", "w": 12},
        {"t": "Desde", "k": "desde", "w": 12},
        {"t": "Hasta", "k": "hasta", "w": 12},
    ], fam, dec, sumar=[])
    return _guardar(wb)
