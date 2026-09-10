"""Tablero del estudio contable: estado de todos los clientes en una pantalla.

Recorre el directorio de empresas (base de control) y, para cada una, abre su
base y calcula unos pocos indicadores del período: movimientos, posición de IVA,
cartera vencida y la fecha de vencimiento en la SET.
"""
from __future__ import annotations

import calendar
from datetime import date

from . import config
from .db import conectar_empresa, inicializar

# Calendario perpetuo de vencimientos de la SET (RG 38/2020): el día de
# presentación del mes siguiente según la última cifra del RUC.
VENCIMIENTO_SET = {0: 7, 1: 9, 2: 11, 3: 13, 4: 15, 5: 17, 6: 19, 7: 21, 8: 23, 9: 25}


def _rango_periodo(periodo: str) -> tuple[str, str]:
    anio, mes = int(periodo[:4]), int(periodo[5:7])
    ult = calendar.monthrange(anio, mes)[1]
    return f"{periodo}-01", f"{periodo}-{ult:02d}"


def vencimiento_set(ruc: str | None, periodo: str) -> str | None:
    """Fecha (ISO) en que vence la declaración de IVA de `periodo` en la SET."""
    if not ruc:
        return None
    digs = [c for c in str(ruc) if c.isdigit()]
    if not digs:
        return None
    dia = VENCIMIENTO_SET[int(digs[-1])]
    anio, mes = int(periodo[:4]), int(periodo[5:7])
    mes += 1
    if mes > 12:
        mes, anio = 1, anio + 1
    dia = min(dia, calendar.monthrange(anio, mes)[1])
    return date(anio, mes, dia).isoformat()


def _kpis_cliente(con, emp: dict, periodo: str, hoy: str) -> dict:
    d, h = _rango_periodo(periodo)
    out: dict = {"alertas": []}

    fila = con.execute(
        "SELECT MAX(fecha) AS u, "
        "SUM(CASE WHEN fecha BETWEEN ? AND ? THEN 1 ELSE 0 END) AS n "
        "FROM asiento WHERE anulado = 0", (d, h)).fetchone()
    out["ultimo_asiento"] = fila["u"]
    out["asientos_periodo"] = fila["n"] or 0

    if (emp.get("regimen_iva") or "general") != "ninguno":
        try:
            from .libros_fiscales import resumen_iva
            r = resumen_iva(con, d, h)
            out["iva"] = {"debito": r["debito_fiscal"], "credito": r["credito_fiscal"],
                          "saldo": r["saldo"], "resultado": r["resultado"]}
        except Exception:
            out["iva"] = None

    try:
        from . import cartera
        pend = cartera.pendientes(con, "COBRAR", hoy)
        out["cobrar_vencido"] = round(sum(f["pendiente"] for f in pend if f["dias_vencido"] > 0), 2)
    except Exception:
        out["cobrar_vencido"] = 0.0

    out["vence_iva"] = vencimiento_set(emp.get("ruc"), periodo)

    # alertas
    if not out["asientos_periodo"]:
        out["alertas"].append({"tipo": "sin_movimientos", "texto": "Sin movimientos en el periodo"})
    iva = out.get("iva")
    if iva and iva["resultado"] == "A PAGAR" and iva["saldo"] > 0:
        out["alertas"].append({"tipo": "iva_a_pagar",
                               "texto": f"IVA a pagar: {iva['saldo']:,.0f}"})
    if out["vence_iva"]:
        dias = (date.fromisoformat(out["vence_iva"]) - date.fromisoformat(hoy)).days
        if 0 <= dias <= 5:
            out["alertas"].append({"tipo": "vence_pronto",
                                   "texto": f"IVA vence en {dias} dia(s)"})
        elif dias < 0:
            out["alertas"].append({"tipo": "vencido",
                                   "texto": f"IVA de {periodo} vencido"})
    if out["cobrar_vencido"] > 0:
        out["alertas"].append({"tipo": "cartera",
                               "texto": f"Cartera vencida: {out['cobrar_vencido']:,.0f}"})
    return out


def tablero(con_control, periodo: str | None = None, hoy: str | None = None) -> dict:
    hoy = hoy or date.today().isoformat()
    periodo = periodo or hoy[:7]
    from . import empresas as _emp
    clientes = []
    for emp in _emp.listar(con_control):
        if not emp.get("activa"):
            continue
        fila = {k: emp.get(k) for k in ("slug", "nombre", "ruc", "dv", "tipo_persona",
                                        "regimen_iva", "regimen_renta", "mes_cierre")}
        try:
            c = conectar_empresa(emp["slug"])
            try:
                inicializar(c)
                fila.update(_kpis_cliente(c, emp, periodo, hoy))
            finally:
                c.close()
        except Exception as e:  # una base caída no debe tumbar el tablero
            fila["error"] = str(e)
            fila["alertas"] = [{"tipo": "error", "texto": "No se pudo leer la base"}]
        clientes.append(fila)

    resumen = {
        "clientes": len(clientes),
        "con_alertas": sum(1 for c in clientes if c.get("alertas")),
        "iva_a_pagar_total": round(sum(
            (c.get("iva") or {}).get("saldo", 0)
            for c in clientes if (c.get("iva") or {}).get("resultado") == "A PAGAR"), 2),
    }
    return {"periodo": periodo, "hoy": hoy, "resumen": resumen, "clientes": clientes}


# --------------------------------------------------------------- checklist mensual
# (clave, etiqueta, auto): auto=True lo detecta el sistema, False es manual.
CHECKLIST_ITEMS = [
    ("ventas", "Cargó ventas", True),
    ("compras", "Cargó compras", True),
    ("banco", "Concilió banco", False),
    ("iva", "Presentó IVA (Marangatú)", False),
    ("nomina", "Cargó nómina", True),
    ("honorario", "Facturó honorarios", True),
    ("cierre", "Cerró el mes", True),
]


def _auto_estado(c, emp, periodo, clave, con_control):
    """True/False si el item `clave` se puede detectar solo; None si es manual."""
    d, h = _rango_periodo(periodo)
    try:
        if clave == "ventas":
            return c.execute("SELECT 1 FROM factura WHERE tipo='VENTA' AND fecha BETWEEN ? AND ? LIMIT 1",
                             (d, h)).fetchone() is not None
        if clave == "compras":
            return c.execute("SELECT 1 FROM factura WHERE tipo='COMPRA' AND fecha BETWEEN ? AND ? LIMIT 1",
                             (d, h)).fetchone() is not None
        if clave == "nomina":
            return c.execute("SELECT 1 FROM nomina WHERE tipo='MENSUAL' AND estado!='ANULADA' "
                             "AND periodo=? LIMIT 1", (periodo,)).fetchone() is not None
        if clave == "cierre":
            anio = int(periodo[:4])
            r = c.execute("SELECT cerrado FROM ejercicio WHERE anio=?", (anio,)).fetchone()
            return bool(r and r["cerrado"])
        if clave == "honorario":
            r = con_control.execute("SELECT emitido FROM honorario WHERE empresa_slug=? AND periodo=?",
                                    (emp["slug"], periodo)).fetchone()
            return bool(r and r["emitido"])
    except Exception:
        return None
    return None


def checklist(con_control, periodo: str | None = None) -> dict:
    from . import empresas as _emp
    periodo = periodo or date.today().isoformat()[:7]
    manual = {}
    for r in con_control.execute(
            "SELECT empresa_slug, clave, hecho, nota FROM tarea_mes WHERE periodo=?", (periodo,)):
        manual[(r["empresa_slug"], r["clave"])] = (bool(r["hecho"]), r["nota"])

    clientes = []
    for emp in _emp.listar(con_control):
        if not emp.get("activa"):
            continue
        items = []
        try:
            c = conectar_empresa(emp["slug"])
            try:
                inicializar(c)
                for clave, label, auto in CHECKLIST_ITEMS:
                    a = _auto_estado(c, emp, periodo, clave, con_control) if auto else None
                    m = manual.get((emp["slug"], clave))
                    hecho = a if a is not None else (m[0] if m else False)
                    items.append({"clave": clave, "label": label, "auto": auto,
                                  "hecho": bool(hecho),
                                  "nota": (m[1] if m else None)})
            finally:
                c.close()
        except Exception:
            for clave, label, auto in CHECKLIST_ITEMS:
                items.append({"clave": clave, "label": label, "auto": auto, "hecho": False, "nota": None})
        clientes.append({"slug": emp["slug"], "nombre": emp["nombre"],
                         "items": items,
                         "hechos": sum(1 for i in items if i["hecho"]),
                         "total": len(items)})
    return {"periodo": periodo, "items": [{"clave": k, "label": l, "auto": a}
                                          for k, l, a in CHECKLIST_ITEMS],
            "clientes": clientes}


def checklist_set(con_control, slug, periodo, clave, hecho, nota=None, usuario="sistema"):
    from .db import auditar
    con_control.execute(
        "INSERT INTO tarea_mes (empresa_slug, periodo, clave, hecho, hecho_en, nota) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(empresa_slug, periodo, clave) DO UPDATE SET hecho=excluded.hecho, "
        "hecho_en=excluded.hecho_en, nota=excluded.nota",
        (slug, periodo, clave, int(bool(hecho)),
         date.today().isoformat() if hecho else None, nota))
    auditar(con_control, "checklist", "tarea_mes", f"{slug}/{periodo}/{clave}",
            "hecho" if hecho else "pendiente", usuario)
    con_control.commit()


# --------------------------------------------------------------- cola operativa
def cola_operativa(con_control, periodo: str | None = None, hoy: str | None = None) -> dict:
    """Devuelve una única lista priorizada del trabajo pendiente del estudio.

    Reúne vencimientos y tareas mensuales incompletas que antes estaban en dos
    pantallas distintas. No marca nada automáticamente: cada elemento conserva
    su origen y, por lo tanto, sigue siendo auditable desde el checklist.
    """
    hoy = hoy or date.today().isoformat()
    periodo = periodo or hoy[:7]
    prioridad_tarea = {
        "ventas": 2, "compras": 2, "banco": 2, "nomina": 2,
        "iva": 2, "honorario": 1, "cierre": 1,
    }
    tareas = []

    # Un horizonte mayor que la campana diaria permite planificar trabajo,
    # mientras que `avisos` mantiene los vencidos primero por urgencia 3.
    for aviso in avisos(con_control, hoy=hoy, dias_aviso=30)["avisos"]:
        tareas.append({
            "id": f"aviso:{aviso['slug']}:{aviso['tipo']}:{aviso.get('fecha') or ''}",
            "origen": "aviso",
            "slug": aviso["slug"],
            "cliente": aviso["cliente"],
            "tipo": aviso["tipo"],
            "titulo": aviso["texto"],
            "urgencia": aviso["urgencia"],
            "fecha": aviso.get("fecha"),
            "periodo": periodo,
            "manual": False,
        })

    for cliente in checklist(con_control, periodo)["clientes"]:
        for item in cliente["items"]:
            if item["hecho"]:
                continue
            tareas.append({
                "id": f"checklist:{cliente['slug']}:{periodo}:{item['clave']}",
                "origen": "checklist",
                "slug": cliente["slug"],
                "cliente": cliente["nombre"],
                "tipo": item["clave"],
                "titulo": item["label"],
                "urgencia": prioridad_tarea.get(item["clave"], 1),
                "fecha": None,
                "periodo": periodo,
                "manual": not item["auto"],
            })

    tareas.sort(key=lambda t: (-t["urgencia"], t["fecha"] or "9999-12-31",
                               t["cliente"].lower(), t["titulo"]))
    return {
        "hoy": hoy,
        "periodo": periodo,
        "resumen": {
            "total": len(tareas),
            "criticas": sum(1 for t in tareas if t["urgencia"] == 3),
            "clientes": len({t["slug"] for t in tareas}),
        },
        "tareas": tareas,
    }


# --------------------------------------------------------------- avisos de vencimiento
def _mes_anterior(periodo: str) -> str:
    anio, mes = int(periodo[:4]), int(periodo[5:7])
    mes -= 1
    if mes < 1:
        mes, anio = 12, anio - 1
    return f"{anio:04d}-{mes:02d}"


def avisos(con_control, hoy: str | None = None, dias_aviso: int = 7) -> dict:
    """Recorre todos los clientes activos y arma la lista de avisos de vencimiento:
    IVA (por vencer / vencido), honorarios pendientes, cierre del ejercicio, timbrado.
    """
    from . import empresas as _emp
    hoy = hoy or date.today().isoformat()
    hoy_d = date.fromisoformat(hoy)
    per_actual = hoy[:7]
    per_iva = _mes_anterior(per_actual)   # el IVA que se declara ahora es el del mes pasado

    # tareas marcadas como hechas (para no avisar de lo ya presentado)
    hechas = set()
    for r in con_control.execute(
            "SELECT empresa_slug, clave FROM tarea_mes WHERE hecho=1 AND periodo=?", (per_iva,)):
        hechas.add((r["empresa_slug"], r["clave"]))

    out = []
    for emp in _emp.listar(con_control):
        if not emp.get("activa"):
            continue
        slug, nombre = emp["slug"], emp["nombre"]

        # --- IVA ---
        if (emp.get("regimen_iva") or "general") != "ninguno":
            v = vencimiento_set(emp.get("ruc"), per_iva)
            if v:
                dias = (date.fromisoformat(v) - hoy_d).days
                presentado = (slug, "iva") in hechas
                if not presentado and dias < 0:
                    out.append({"slug": slug, "cliente": nombre, "tipo": "iva_vencido",
                                "urgencia": 3, "fecha": v,
                                "texto": f"IVA de {per_iva} VENCIDO ({-dias} día(s))"})
                elif not presentado and 0 <= dias <= dias_aviso:
                    out.append({"slug": slug, "cliente": nombre, "tipo": "iva_por_vencer",
                                "urgencia": 2, "fecha": v,
                                "texto": f"IVA de {per_iva} vence en {dias} día(s) ({v})"})

        # --- honorarios del mes ---
        h = con_control.execute(
            "SELECT emitido, pagado FROM honorario WHERE empresa_slug=? AND periodo=?",
            (slug, per_actual)).fetchone()
        plan = con_control.execute(
            "SELECT monto FROM honorario_plan WHERE empresa_slug=?", (slug,)).fetchone()
        if plan and plan["monto"] > 0:
            if not h:
                out.append({"slug": slug, "cliente": nombre, "tipo": "honorario_sin_generar",
                            "urgencia": 1, "fecha": None,
                            "texto": f"Honorario de {per_actual} sin generar"})
            elif not h["pagado"]:
                out.append({"slug": slug, "cliente": nombre, "tipo": "honorario_impago",
                            "urgencia": 1, "fecha": None,
                            "texto": f"Honorario de {per_actual} sin cobrar"})

        # --- cierre del ejercicio + timbrado (requieren abrir la base del cliente) ---
        try:
            c = conectar_empresa(slug)
            try:
                inicializar(c)
                mc = int(emp.get("mes_cierre") or 12)
                if hoy_d.month == (mc % 12) + 1:   # el mes siguiente al cierre
                    anio_cierre = hoy_d.year if mc != 12 else hoy_d.year - 1
                    r = c.execute("SELECT cerrado FROM ejercicio WHERE anio=?", (anio_cierre,)).fetchone()
                    if r and not r["cerrado"]:
                        out.append({"slug": slug, "cliente": nombre, "tipo": "cierre_pendiente",
                                    "urgencia": 2, "fecha": None,
                                    "texto": f"Cierre del ejercicio {anio_cierre} pendiente"})
                vto = config.get(c, "fe_timbrado_vence", "")
                if vto:
                    try:
                        d = (date.fromisoformat(vto) - hoy_d).days
                        if d < 0:
                            out.append({"slug": slug, "cliente": nombre, "tipo": "timbrado_vencido",
                                        "urgencia": 3, "fecha": vto,
                                        "texto": f"Timbrado VENCIDO el {vto}"})
                        elif d <= 30:
                            out.append({"slug": slug, "cliente": nombre, "tipo": "timbrado_por_vencer",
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
            "criticos": sum(1 for a in out if a["urgencia"] == 3),
            "avisos": out}
