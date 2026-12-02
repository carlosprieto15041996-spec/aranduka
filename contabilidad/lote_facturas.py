"""Bandeja de facturas leídas en lote.

El contador sube hasta 50 fotos/PDF/XML de una vez; cada una queda como un
borrador en `borrador_factura`, se lee en segundo plano (OCR o XML SIFEN) y
después se revisa y registra una por una desde la pantalla de Facturas. Nada se
registra solo: un borrador LISTO no toca la contabilidad hasta que el contador
lo guarda como factura.

Estados: PENDIENTE (en cola) -> LEYENDO -> LISTO | ERROR; LISTO -> REGISTRADA
al guardar la factura. Descartar borra el borrador.

La lectura en sí (OCR, configuración de las IA) vive en api/main.py; acá solo
el registro de la bandeja, sin commits ocultos: cada función comitea lo suyo.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

MAX_EN_BANDEJA = 200          # borradores sin registrar a la vez
MAX_POR_SUBIDA = 50
_TRABADO_MIN = 10             # un LEYENDO más viejo que esto se considera interrumpido


class ErrorLote(Exception):
    pass


def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def abiertos(con: sqlite3.Connection) -> int:
    return con.execute("SELECT COUNT(*) AS n FROM borrador_factura "
                       "WHERE estado <> 'REGISTRADA'").fetchone()["n"]


def crear(con: sqlite3.Connection, archivo: str, imagen: str | None, *, usuario: str = "sistema",
          estado: str = "PENDIENTE", resultado: dict | None = None,
          error: str | None = None) -> int:
    if abiertos(con) >= MAX_EN_BANDEJA:
        raise ErrorLote(f"La bandeja ya tiene {MAX_EN_BANDEJA} facturas sin registrar: "
                        "revisá o descartá algunas antes de subir más")
    cur = con.execute(
        "INSERT INTO borrador_factura (archivo, imagen, estado, resultado, error, usuario) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        ((archivo or "archivo")[:200], imagen, estado,
         json.dumps(resultado, ensure_ascii=False) if resultado is not None else None,
         error, usuario))
    con.commit()
    return cur.lastrowid


def tomar(con: sqlite3.Connection, borrador_id: int) -> sqlite3.Row | None:
    """Pasa un PENDIENTE a LEYENDO; None si otro ya lo tomó o ya no está pendiente."""
    cur = con.execute("UPDATE borrador_factura SET estado = 'LEYENDO', leyendo_desde = ? "
                      "WHERE id = ? AND estado = 'PENDIENTE'", (_ahora(), borrador_id))
    con.commit()
    if cur.rowcount != 1:
        return None
    return con.execute("SELECT * FROM borrador_factura WHERE id = ?", (borrador_id,)).fetchone()


def guardar_lectura(con: sqlite3.Connection, borrador_id: int, resultado: dict) -> None:
    con.execute("UPDATE borrador_factura SET estado = 'LISTO', resultado = ?, error = NULL "
                "WHERE id = ? AND estado = 'LEYENDO'",
                (json.dumps(resultado, ensure_ascii=False), borrador_id))
    con.commit()


def guardar_error(con: sqlite3.Connection, borrador_id: int, error: str) -> None:
    con.execute("UPDATE borrador_factura SET estado = 'ERROR', error = ? "
                "WHERE id = ? AND estado IN ('LEYENDO','PENDIENTE')", (error[:500], borrador_id))
    con.commit()


def reintentar(con: sqlite3.Connection, borrador_id: int) -> None:
    r = _obtener(con, borrador_id)
    if r["estado"] not in ("ERROR", "LISTO"):
        raise ErrorLote("Solo se vuelve a leer una factura con error o ya leída")
    if not r["imagen"] or str(r["imagen"]).endswith(".xml"):
        raise ErrorLote("Un XML no se vuelve a leer: descartalo y subilo de nuevo")
    con.execute("UPDATE borrador_factura SET estado = 'PENDIENTE', error = NULL, resultado = NULL "
                "WHERE id = ?", (borrador_id,))
    con.commit()


def interrumpidos(con: sqlite3.Connection, en_cola: set[int]) -> list[int]:
    """Borradores que quedaron sin leer porque el servidor se reinició: PENDIENTE
    que no está en la cola de este proceso, o LEYENDO hace demasiado. Vuelven a
    PENDIENTE y se devuelven sus ids para encolarlos."""
    limite = (datetime.now() - timedelta(minutes=_TRABADO_MIN)).isoformat(timespec="seconds")
    ids = []
    for r in con.execute("SELECT id, estado, leyendo_desde FROM borrador_factura "
                         "WHERE estado IN ('PENDIENTE','LEYENDO')"):
        if r["id"] in en_cola:
            continue
        if r["estado"] == "PENDIENTE" or (r["leyendo_desde"] or "") < limite:
            ids.append(r["id"])
    for i in ids:
        con.execute("UPDATE borrador_factura SET estado = 'PENDIENTE' WHERE id = ?", (i,))
    con.commit()
    return ids


def _obtener(con, borrador_id: int) -> sqlite3.Row:
    r = con.execute("SELECT * FROM borrador_factura WHERE id = ?", (borrador_id,)).fetchone()
    if r is None:
        raise ErrorLote("Esa factura ya no está en la bandeja")
    return r


def _resumen(r) -> dict:
    d = {"id": r["id"], "archivo": r["archivo"], "estado": r["estado"], "error": r["error"],
         "factura_id": r["factura_id"], "creado_en": r["creado_en"]}
    if r["resultado"]:
        try:
            x = json.loads(r["resultado"])
        except ValueError:
            x = {}
        c = x.get("campos") or {}
        tercero = (x.get("tercero") or {}).get("nombre") or c.get("nombre_tercero_sugerido") or \
            (c.get("nombre_receptor") if x.get("tipo") == "VENTA" else c.get("nombre_emisor"))
        d.update({"tipo": x.get("tipo"), "numero": c.get("numero"), "fecha": c.get("fecha"),
                  "total": c.get("total"), "tercero": tercero, "ruc": x.get("ruc_tercero"),
                  "confianza": c.get("confianza"), "motor": x.get("motor"),
                  "aviso": x.get("aviso"),
                  "revisar": len(c.get("revisar") or []) + (1 if c.get("monto_dudoso") else 0)})
    return d


def listar(con: sqlite3.Connection, incluir_registradas: bool = False) -> list[dict]:
    sql = "SELECT * FROM borrador_factura"
    if not incluir_registradas:
        sql += " WHERE estado <> 'REGISTRADA'"
    return [_resumen(r) for r in con.execute(sql + " ORDER BY id")]


def obtener(con: sqlite3.Connection, borrador_id: int) -> dict:
    r = _obtener(con, borrador_id)
    if r["estado"] != "LISTO":
        raise ErrorLote({"PENDIENTE": "Todavía no se leyó", "LEYENDO": "Se está leyendo",
                         "ERROR": "No se pudo leer: reintentá o descartala",
                         "REGISTRADA": "Ya está registrada"}.get(r["estado"], "No disponible"))
    return {**json.loads(r["resultado"]), "borrador_id": r["id"]}


def marcar_registrada(con: sqlite3.Connection, borrador_id: int, factura_id: int) -> None:
    con.execute("UPDATE borrador_factura SET estado = 'REGISTRADA', factura_id = ? "
                "WHERE id = ? AND estado = 'LISTO'", (factura_id, borrador_id))
    con.commit()


def descartar(con: sqlite3.Connection, borrador_id: int) -> None:
    """Saca el borrador de la bandeja (y su archivo, si ninguna factura lo usa)."""
    r = _obtener(con, borrador_id)
    if r["estado"] == "REGISTRADA":
        raise ErrorLote("Ya está registrada: anulá la factura si hace falta")
    try:
        con.execute("DELETE FROM borrador_factura WHERE id = ?", (borrador_id,))
        if r["imagen"] and not con.execute("SELECT 1 FROM factura WHERE imagen = ?",
                                           (r["imagen"],)).fetchone():
            con.execute("DELETE FROM adjunto WHERE nombre = ?", (r["imagen"],))
        con.commit()
    except Exception:
        con.rollback()
        raise
