"""Tablero del estudio contable: estado de todos los clientes en una pantalla.

Recorre el directorio de empresas (base de control) y, para cada una, abre su
base y calcula unos pocos indicadores del período: movimientos, posición de IVA,
cartera vencida y la fecha de vencimiento en la SET.
"""
from __future__ import annotations

import calendar
from datetime import date

from . import config, vencimientos
from .db import conectar_empresa, inicializar

# Calendario perpetuo de vencimientos de la SET (RG 38/2020). El catálogo
# completo de obligaciones y el cálculo de fechas (con traslado al día hábil)
# viven en contabilidad/vencimientos.py; acá se re-exporta por compatibilidad.
VENCIMIENTO_SET = vencimientos.DIA_PERPETUO


def _scope(usuario: str | None, rol: str | None) -> bool:
    return bool(usuario) and (rol or "ADMIN").upper() != "ADMIN"


def _rango_periodo(periodo: str) -> tuple[str, str]:
    anio, mes = int(periodo[:4]), int(periodo[5:7])
    ult = calendar.monthrange(anio, mes)[1]
    return f"{periodo}-01", f"{periodo}-{ult:02d}"


def vencimiento_set(ruc: str | None, periodo: str, con_control=None) -> str | None:
    """Fecha (ISO) en que vence la declaración de IVA de `periodo`, ya trasladada
    al primer día hábil siguiente (delegado en `vencimientos`)."""
    return vencimientos.vencimiento("iva_f120", periodo, ruc, con_control=con_control)


def _kpis_cliente(con, emp: dict, periodo: str, hoy: str, con_control=None) -> dict:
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

    out["vence_iva"] = vencimiento_set(emp.get("ruc"), periodo, con_control)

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


def tablero(con_control, periodo: str | None = None, hoy: str | None = None,
            *, usuario: str | None = None, rol: str | None = None) -> dict:
    hoy = hoy or date.today().isoformat()
    periodo = periodo or hoy[:7]
    from . import empresas as _emp
    clientes = []
    for emp in _emp.listar(con_control, usuario=usuario, solo_asignadas=_scope(usuario, rol)):
        if not emp.get("activa"):
            continue
        fila = {k: emp.get(k) for k in ("slug", "nombre", "ruc", "dv", "tipo_persona",
                                        "regimen_iva", "regimen_renta", "mes_cierre")}
        try:
            c = conectar_empresa(emp["slug"])
            try:
                inicializar(c)
                fila.update(_kpis_cliente(c, emp, periodo, hoy, con_control))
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
# El estado fiscal (IVA presentado, retenciones, renta…) vive en la tabla
# `presentacion` / el calendario de vencimientos. Acá quedan sólo los ítems
# operativos internos del estudio (sin acuse ni vencimiento SET).
CHECKLIST_ITEMS = [
    ("ventas", "Cargó ventas", True),
    ("compras", "Cargó compras", True),
    ("banco", "Concilió banco", False),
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


def checklist(con_control, periodo: str | None = None,
              *, usuario: str | None = None, rol: str | None = None) -> dict:
    from . import empresas as _emp
    periodo = periodo or date.today().isoformat()[:7]
    manual = {}
    for r in con_control.execute(
            "SELECT empresa_slug, clave, hecho, nota FROM tarea_mes WHERE periodo=?", (periodo,)):
        manual[(r["empresa_slug"], r["clave"])] = (bool(r["hecho"]), r["nota"])

    clientes = []
    for emp in _emp.listar(con_control, usuario=usuario, solo_asignadas=_scope(usuario, rol)):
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
def cola_operativa(con_control, periodo: str | None = None, hoy: str | None = None,
                   *, usuario: str | None = None, rol: str | None = None) -> dict:
    """Devuelve una única lista priorizada del trabajo pendiente del estudio.

    Reúne vencimientos y tareas mensuales incompletas que antes estaban en dos
    pantallas distintas. No marca nada automáticamente: cada elemento conserva
    su origen y, por lo tanto, sigue siendo auditable desde el checklist.
    """
    hoy = hoy or date.today().isoformat()
    periodo = periodo or hoy[:7]
    prioridad_tarea = {
        "ventas": 2, "compras": 2, "banco": 2, "nomina": 2,
        "honorario": 1, "cierre": 1,
    }
    tareas = []

    # Un horizonte mayor que la campana diaria permite planificar trabajo,
    # mientras que `avisos` mantiene los vencidos primero por urgencia 3.
    for aviso in avisos(con_control, hoy=hoy, dias_aviso=30,
                        usuario=usuario, rol=rol)["avisos"]:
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

    for cliente in checklist(con_control, periodo, usuario=usuario, rol=rol)["clientes"]:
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
def avisos(con_control, hoy: str | None = None, dias_aviso: int = 7,
           *, usuario: str | None = None, rol: str | None = None) -> dict:
    """Lista de avisos de vencimiento del estudio (IVA, retenciones, cierre del
    ejercicio, honorarios, timbrado). Delega en `vencimientos.avisos`, que
    recorre el catálogo completo de obligaciones y la tabla `presentacion`.

    Sin `usuario`/`rol` devuelve el digest de todo el estudio (lo usa
    `notificaciones.enviar_avisos` y el cron)."""
    return vencimientos.avisos(con_control, hoy=hoy, dias_aviso=dias_aviso,
                               usuario=usuario, rol=rol)
