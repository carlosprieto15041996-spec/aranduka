"""Honorarios del estudio: lo que el contador le cobra a cada cliente.

Vive en la base de **control** (es la facturación propia del estudio, no la
contabilidad de un cliente). Un `honorario_plan` guarda el monto mensual pactado;
`generar_mes` crea el honorario del período para cada cliente con plan.
"""
from __future__ import annotations

from datetime import date

from .db import auditar


def plan_get(con_control, slug: str) -> dict:
    r = con_control.execute(
        "SELECT monto, moneda FROM honorario_plan WHERE empresa_slug = ?", (slug,)).fetchone()
    return {"monto": r["monto"], "moneda": r["moneda"]} if r else {"monto": 0.0, "moneda": "PYG"}


def plan_set(con_control, slug: str, monto: float, moneda: str = "PYG",
             usuario: str = "sistema") -> dict:
    monto = round(float(monto or 0), 2)
    con_control.execute(
        "INSERT INTO honorario_plan (empresa_slug, monto, moneda, actualizado) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(empresa_slug) DO UPDATE SET monto = excluded.monto, "
        "moneda = excluded.moneda, actualizado = excluded.actualizado",
        (slug, monto, moneda or "PYG", date.today().isoformat()))
    auditar(con_control, "editar", "honorario_plan", slug, f"monto={monto}", usuario)
    con_control.commit()
    return {"monto": monto, "moneda": moneda or "PYG"}


def _fila(r) -> dict:
    d = dict(r)
    d["emitido"] = bool(d["emitido"])
    d["pagado"] = bool(d["pagado"])
    return d


def listar(con_control, periodo: str | None = None) -> list[dict]:
    sql = "SELECT * FROM honorario"
    p: list = []
    if periodo:
        sql += " WHERE periodo = ?"
        p.append(periodo)
    sql += " ORDER BY periodo DESC, empresa_slug"
    return [_fila(r) for r in con_control.execute(sql, p)]


def registrar(con_control, slug: str, periodo: str, monto: float, *,
              concepto: str = "Honorarios contables", moneda: str = "PYG",
              notas: str | None = None, usuario: str = "sistema") -> dict:
    monto = round(float(monto or 0), 2)
    cur = con_control.execute(
        "INSERT INTO honorario (empresa_slug, periodo, concepto, monto, moneda, notas) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(empresa_slug, periodo) DO UPDATE SET monto = excluded.monto, "
        "moneda = excluded.moneda, concepto = excluded.concepto, notas = excluded.notas",
        (slug, periodo, concepto, monto, moneda or "PYG", notas))
    auditar(con_control, "crear", "honorario", f"{slug}/{periodo}", f"monto={monto}", usuario)
    con_control.commit()
    r = con_control.execute(
        "SELECT * FROM honorario WHERE empresa_slug = ? AND periodo = ?", (slug, periodo)).fetchone()
    return _fila(r)


def generar_mes(con_control, periodo: str, usuario: str = "sistema") -> dict:
    """Crea el honorario de `periodo` para cada cliente activo con plan > 0."""
    from . import empresas as _emp
    creados = 0
    for e in _emp.listar(con_control):
        if not e.get("activa"):
            continue
        plan = plan_get(con_control, e["slug"])
        if plan["monto"] <= 0:
            continue
        existe = con_control.execute(
            "SELECT 1 FROM honorario WHERE empresa_slug = ? AND periodo = ?",
            (e["slug"], periodo)).fetchone()
        if existe:
            continue
        con_control.execute(
            "INSERT INTO honorario (empresa_slug, periodo, monto, moneda) VALUES (?, ?, ?, ?)",
            (e["slug"], periodo, plan["monto"], plan["moneda"]))
        creados += 1
    if creados:
        auditar(con_control, "generar", "honorario", periodo, f"{creados} honorarios", usuario)
    con_control.commit()
    return {"periodo": periodo, "creados": creados}


def marcar_emitido(con_control, hon_id: int, numero: str | None = None,
                   usuario: str = "sistema") -> dict:
    con_control.execute(
        "UPDATE honorario SET emitido = 1, fecha_emision = ?, numero = COALESCE(?, numero) "
        "WHERE id = ?", (date.today().isoformat(), numero, hon_id))
    auditar(con_control, "emitir", "honorario", hon_id, numero, usuario)
    con_control.commit()
    return _fila(con_control.execute("SELECT * FROM honorario WHERE id = ?", (hon_id,)).fetchone())


def marcar_pagado(con_control, hon_id: int, fecha: str | None = None, *,
                  monto_cobrado: float | None = None, usuario: str = "sistema") -> dict:
    """`monto_cobrado` es el neto realmente depositado, si el cliente retuvo
    IVA/Renta al pagar (habitual en honorarios profesionales en Paraguay). Si
    no se especifica, se asume que se cobró el monto facturado completo."""
    f = fecha or date.today().isoformat()
    con_control.execute(
        "UPDATE honorario SET pagado = 1, fecha_pago = ?, monto_cobrado = ? WHERE id = ?",
        (f, monto_cobrado, hon_id))
    auditar(con_control, "cobrar", "honorario", hon_id, f, usuario)
    con_control.commit()
    return _fila(con_control.execute("SELECT * FROM honorario WHERE id = ?", (hon_id,)).fetchone())


def resumen(con_control, periodo: str | None = None) -> dict:
    hs = listar(con_control, periodo)
    monedas: dict[str, dict] = {}
    for h in hs:
        m = monedas.setdefault(h["moneda"], {"facturado": 0.0, "cobrado": 0.0})
        m["facturado"] += h["monto"]
        if h["pagado"]:
            m["cobrado"] += h["monto_cobrado"] if h["monto_cobrado"] is not None else h["monto"]
    principal = "PYG" if "PYG" in monedas else next(iter(monedas), "PYG")
    v = monedas.get(principal, {"facturado": 0.0, "cobrado": 0.0})
    out = {"honorarios": len(hs), "moneda": principal,
           "facturado": round(v["facturado"], 2), "cobrado": round(v["cobrado"], 2),
           "pendiente": round(v["facturado"] - v["cobrado"], 2)}
    if len(monedas) > 1:
        # más de una moneda entre los honorarios del período: sumarlas todas
        # como si fueran la misma unidad da un número sin sentido económico,
        # así que el total principal (arriba) queda acotado a `principal` y
        # el resto se expone aparte, por moneda.
        out["por_moneda"] = {
            m: {"facturado": round(vv["facturado"], 2), "cobrado": round(vv["cobrado"], 2),
                "pendiente": round(vv["facturado"] - vv["cobrado"], 2)}
            for m, vv in monedas.items()
        }
    return out


def aging(con_control, a_fecha: str | None = None) -> dict:
    """Antigüedad de saldos: honorarios emitidos y sin cobrar, agrupados por
    días transcurridos desde la emisión (no hay fecha de vencimiento propia
    en `honorario`; se usa fecha_emision como referencia, igual que hace
    cartera.vencidos() con el vencimiento del documento)."""
    a_fecha = a_fecha or date.today().isoformat()
    hoy = date.fromisoformat(a_fecha)
    tramos = {"0-30": 0.0, "31-60": 0.0, "61-90": 0.0, "+90": 0.0}
    filas = []
    for h in con_control.execute(
            "SELECT * FROM honorario WHERE emitido = 1 AND pagado = 0 "
            "AND fecha_emision IS NOT NULL ORDER BY fecha_emision"):
        h = dict(h)
        dias = (hoy - date.fromisoformat(h["fecha_emision"])).days
        tramo = "0-30" if dias <= 30 else "31-60" if dias <= 60 else "61-90" if dias <= 90 else "+90"
        tramos[tramo] += h["monto"]
        filas.append({**h, "dias": dias, "tramo": tramo})
    return {"a_fecha": a_fecha, "honorarios": filas,
            "por_tramo": {k: round(v, 2) for k, v in tramos.items()},
            "total": round(sum(tramos.values()), 2)}


def tablero(con_control, periodo: str | None = None) -> dict:
    from . import empresas as _emp
    periodo = periodo or date.today().isoformat()[:7]
    porper = {h["empresa_slug"]: h for h in listar(con_control, periodo)}
    clientes = []
    for e in _emp.listar(con_control):
        if not e.get("activa"):
            continue
        clientes.append({
            "slug": e["slug"], "nombre": e["nombre"],
            "plan": plan_get(con_control, e["slug"])["monto"],
            "honorario": porper.get(e["slug"]),
        })
    return {"periodo": periodo, "resumen": resumen(con_control, periodo), "clientes": clientes}
