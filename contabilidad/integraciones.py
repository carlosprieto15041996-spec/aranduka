"""Integraciones con sistemas externos (e-commerce, TPV, CRM, bancos).

Modelo de bandeja de entrada idempotente: cada sistema externo registra
`eventos` (identificados por `external_id`); `procesar_pendientes` los convierte
en operaciones del sistema (clientes, documentos de cartera, salidas de
inventario, cobros y, opcionalmente, factura electrónica).

Reintentar el mismo `external_id` no duplica: el evento ya existe y se ignora.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import date

from . import cartera, config, facturacion_electronica as fe, inventario, terceros
from .db import auditar

TIPOS = {"ECOMMERCE", "TPV", "CRM", "BANCO", "OTRO"}


class ErrorIntegracion(Exception):
    pass


# --------------------------------------------------------------- alta
def crear_integracion(con: sqlite3.Connection, slug: str, tipo: str, nombre: str, *,
                      api_key: str | None = None, config_json: dict | None = None,
                      usuario: str = "sistema") -> dict:
    tipo = tipo.upper()
    if tipo not in TIPOS:
        raise ErrorIntegracion(f"Tipo inválido: {tipo}")
    api_key = api_key or secrets.token_urlsafe(24)
    try:
        cur = con.execute(
            "INSERT INTO integracion (slug, tipo, nombre, api_key, config) VALUES (?, ?, ?, ?, ?)",
            (slug, tipo, nombre, api_key, json.dumps(config_json or {})),
        )
    except sqlite3.IntegrityError as e:
        raise ErrorIntegracion(f"Slug duplicado o inválido: {e}") from e
    auditar(con, "crear", "integracion", cur.lastrowid, slug, usuario)
    con.commit()
    return {"id": cur.lastrowid, "slug": slug, "api_key": api_key}


def _integracion(con, slug):
    i = con.execute("SELECT * FROM integracion WHERE slug = ?", (slug,)).fetchone()
    if i is None:
        raise ErrorIntegracion(f"Integración '{slug}' no existe")
    return i


def autenticar(con: sqlite3.Connection, slug: str, api_key: str) -> sqlite3.Row:
    i = _integracion(con, slug)
    if not i["activa"]:
        raise ErrorIntegracion("Integración desactivada")
    if not secrets.compare_digest(api_key or "", i["api_key"]):
        raise ErrorIntegracion("API key inválida")
    return i


# --------------------------------------------------------------- eventos
def registrar_evento(con: sqlite3.Connection, slug: str, external_id: str,
                     tipo_evento: str, payload: dict) -> dict:
    i = _integracion(con, slug)
    existente = con.execute(
        "SELECT id, estado FROM evento_integracion WHERE integracion_id = ? AND external_id = ?",
        (i["id"], external_id),
    ).fetchone()
    if existente:
        return {"id": existente["id"], "estado": existente["estado"], "duplicado": True}
    cur = con.execute(
        "INSERT INTO evento_integracion (integracion_id, external_id, tipo_evento, payload) "
        "VALUES (?, ?, ?, ?)",
        (i["id"], external_id, tipo_evento, json.dumps(payload, ensure_ascii=False)),
    )
    con.commit()
    return {"id": cur.lastrowid, "estado": "PENDIENTE", "duplicado": False}


def procesar_pendientes(con: sqlite3.Connection, slug: str | None = None,
                        usuario: str = "sistema") -> dict:
    sql = ("SELECT e.*, i.slug, i.tipo AS itipo FROM evento_integracion e "
           "JOIN integracion i ON i.id = e.integracion_id WHERE e.estado = 'PENDIENTE'")
    params: list = []
    if slug:
        sql += " AND i.slug = ?"
        params.append(slug)
    sql += " ORDER BY e.id"
    procesados, errores = [], []
    for ev in con.execute(sql, params).fetchall():
        # reclamo atómico: si dos invocaciones concurrentes (webhook + reintento,
        # o webhook + botón manual) leen el mismo evento PENDIENTE, este UPDATE
        # condicionado hace que solo una lo tome -- la otra ve rowcount=0 y lo
        # saltea en vez de despacharlo (y sus efectos: factura, salida de
        # inventario, cobro...) dos veces.
        claim = con.execute(
            "UPDATE evento_integracion SET estado = 'ERROR', resultado = '(procesando)' "
            "WHERE id = ? AND estado = 'PENDIENTE'", (ev["id"],))
        con.commit()
        if claim.rowcount == 0:
            continue
        payload = json.loads(ev["payload"])
        try:
            res = _despachar(con, ev, payload, usuario)
            con.execute(
                "UPDATE evento_integracion SET estado = 'PROCESADO', resultado = ?, "
                "procesado_en = datetime('now') WHERE id = ?",
                (json.dumps(res, ensure_ascii=False), ev["id"]),
            )
            con.commit()
            procesados.append({"evento": ev["id"], "external_id": ev["external_id"], **res})
        except Exception as e:  # noqa: BLE001 - se guarda el error para revisión
            con.execute(
                "UPDATE evento_integracion SET estado = 'ERROR', resultado = ?, "
                "procesado_en = datetime('now') WHERE id = ?",
                (f"{type(e).__name__}: {e}", ev["id"]),
            )
            con.commit()
            errores.append({"evento": ev["id"], "external_id": ev["external_id"], "error": str(e)})
    return {"procesados": procesados, "errores": errores}


def _despachar(con, ev, payload, usuario):
    handler = {"venta": _venta, "pago": _pago}.get(ev["tipo_evento"])
    if handler is None:
        raise ErrorIntegracion(f"Tipo de evento no soportado: {ev['tipo_evento']}")
    cfg = json.loads(_integracion(con, ev["slug"])["config"] or "{}")
    return handler(con, payload, cfg, ev, usuario)


# --------------------------------------------------------------- handlers
def _tercero_de(con, cliente: dict) -> int:
    nif = (cliente or {}).get("ruc") or None
    nombre = (cliente or {}).get("nombre") or "Consumidor final"
    if nif:
        fila = con.execute("SELECT id FROM tercero WHERE tipo = 'CLIENTE' AND nif = ?",
                           (nif,)).fetchone()
        if fila:
            return fila["id"]
    else:
        fila = con.execute("SELECT id FROM tercero WHERE tipo = 'CLIENTE' AND nombre = ?",
                           (nombre,)).fetchone()
        if fila:
            return fila["id"]
    return terceros.crear(con, "CLIENTE", nombre, nif=nif,
                          email=(cliente or {}).get("email"))


def _venta(con, p, cfg, ev, usuario):
    from . import facturas
    fecha = p.get("fecha") or date.today().isoformat()
    numero = p.get("numero") or f"{ev['slug'].upper()}-{ev['external_id']}"
    items = p.get("items") or []
    if not items:
        raise ErrorIntegracion("La venta no trae ítems")
    iva_def = config.get_float(con, "py_iva_general", 0.10)

    fac_items = [facturas.Item(
        descripcion=it.get("descripcion") or it.get("sku") or "Ítem",
        precio_unitario=float(it["precio_unitario"]),
        cantidad=float(it.get("cantidad", 1)),
        iva_tasa=float(it.get("iva", iva_def)),
        sku=it.get("sku")) for it in items]

    tercero_id = _tercero_de(con, p.get("cliente"))
    # facturas.registrar() mueve el stock de los ítems con SKU en la MISMA
    # transacción que la factura (ver contabilidad/facturas.py): si el stock
    # no alcanza, la factura entera se rechaza en vez de quedar registrada
    # con la salida de inventario pendiente de un segundo paso separado que
    # podía fallar sin revertir la factura ya comiteada.
    fid = facturas.registrar(
        con, "VENTA", tercero_id, numero, fecha, fac_items,
        timbrado=p.get("timbrado"),
        condicion="CONTADO" if p.get("pagado") else "CREDITO",
        pagar_inmediato=bool(p.get("pagado")),
        emitir_de=bool(p.get("emitir_de") or cfg.get("emitir_de")),
        origen="INTEGRACION", usuario=usuario)
    f = facturas.obtener(con, fid)
    res = {"tercero_id": tercero_id, "factura_id": fid,
           "cartera_documento_id": f["documento_id"], "total": f["total"]}

    salidas = []
    for it in items:
        sku = it.get("sku")
        if not sku:
            continue
        mid = con.execute(
            "SELECT ms.id FROM movimiento_stock ms JOIN producto pr ON pr.id = ms.producto_id "
            "WHERE pr.sku = ? AND ms.referencia = ? AND ms.tipo = 'SALIDA' "
            "ORDER BY ms.id DESC LIMIT 1", (sku, numero)).fetchone()
        if mid:
            salidas.append({"sku": sku, "movimiento_id": mid["id"]})
    if salidas:
        res["salidas_inventario"] = salidas
    if p.get("pagado"):
        res["cobro_id"] = True
    if f["de_id"]:
        k = fe.kude(con, f["de_id"])
        res["documento_electronico"] = {"id": f["de_id"], "cdc": k["cdc"], "estado": k["estado"]}
    return res


def _pago(con, p, cfg, ev, usuario):
    doc_id = p.get("cartera_documento_id")
    if not doc_id and p.get("documento_numero"):
        # sentido='COBRAR': un pago que llega de un cliente nunca debe poder
        # aplicarse sobre un documento a PAGAR (a un proveedor) que casualmente
        # comparta el mismo número. Si además viene el RUC del cliente, se
        # acota también por tercero para no cruzar el pago con otro cliente.
        sql = "SELECT id FROM documento WHERE numero = ? AND sentido = 'COBRAR'"
        params: list = [p["documento_numero"]]
        nif = (p.get("cliente") or {}).get("ruc")
        if nif:
            sql += " AND tercero_id = (SELECT id FROM tercero WHERE tipo = 'CLIENTE' AND nif = ?)"
            params.append(nif)
        fila = con.execute(sql, params).fetchone()
        doc_id = fila["id"] if fila else None
    if not doc_id:
        raise ErrorIntegracion("No se identificó el documento a cobrar")
    ap = cartera.aplicar(con, doc_id, float(p["importe"]),
                         p.get("fecha") or date.today().isoformat(),
                         medio=p.get("medio", "transferencia"), usuario=usuario)
    return {"cartera_documento_id": doc_id, "cobro_id": ap}


# --------------------------------------------------------------- consulta
def listar_integraciones(con: sqlite3.Connection) -> list[dict]:
    return [{"id": r["id"], "slug": r["slug"], "tipo": r["tipo"], "nombre": r["nombre"],
             "activa": bool(r["activa"])}
            for r in con.execute("SELECT * FROM integracion ORDER BY slug")]


def listar_eventos(con: sqlite3.Connection, slug: str | None = None,
                   estado: str | None = None, limite: int = 100) -> list[dict]:
    sql = ("SELECT e.id, i.slug, e.external_id, e.tipo_evento, e.estado, e.resultado, "
           "e.recibido_en, e.procesado_en FROM evento_integracion e "
           "JOIN integracion i ON i.id = e.integracion_id WHERE 1=1")
    params: list = []
    if slug:
        sql += " AND i.slug = ?"; params.append(slug)
    if estado:
        sql += " AND e.estado = ?"; params.append(estado)
    sql += " ORDER BY e.id DESC LIMIT ?"
    params.append(limite)
    return [dict(r) for r in con.execute(sql, params)]
