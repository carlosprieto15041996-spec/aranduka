"""Bandeja de revisión de facturas leídas (foto, PDF o XML SIFEN).

Se suben muchas facturas de una vez (hasta 50): cada lectura queda guardada
acá como **borrador**, sin tocar la contabilidad. Después el contador las abre
una por una, corrige lo que haga falta y recién ahí las registra (o las
descarta). Como viven en la base de la empresa, la bandeja sigue ahí aunque se
cierre el navegador o se siga desde otra computadora.
"""
from __future__ import annotations

import json
import sqlite3

from .db import auditar

ESTADOS = ("PENDIENTE", "REGISTRADA", "DESCARTADA")


class ErrorBorrador(Exception):
    pass


def guardar(con: sqlite3.Connection, archivo: str | None, lectura: dict,
            usuario: str = "sistema") -> int:
    """Guarda la respuesta de la lectura (lo que devuelve /facturas/ocr o /xml)."""
    c = lectura.get("campos") or {}
    cur = con.execute(
        "INSERT INTO borrador_factura (archivo, imagen, tipo, ruc_tercero, numero, fecha, total, "
        "confianza, motor, aviso, lectura) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ((archivo or "")[:200], lectura.get("imagen"), lectura.get("tipo") or c.get("tipo"),
         lectura.get("ruc_tercero"), c.get("numero"), c.get("fecha"), c.get("total") or 0,
         c.get("confianza") or 0, lectura.get("motor"), lectura.get("aviso"),
         json.dumps(lectura, ensure_ascii=False, default=str)))
    auditar(con, "leer", "borrador_factura", cur.lastrowid, archivo, usuario)
    con.commit()
    return cur.lastrowid


def _fila(r) -> dict:
    d = dict(r)
    d.pop("lectura", None)
    d["revisar"] = bool(d.get("aviso")) or (d.get("confianza") or 0) < 0.8
    return d


def listar(con: sqlite3.Connection, estado: str | None = "PENDIENTE") -> list[dict]:
    sql = ("SELECT id, archivo, imagen, tipo, ruc_tercero, numero, fecha, total, confianza, "
           "motor, aviso, estado, factura_id, creado_en FROM borrador_factura")
    p: list = []
    if estado:
        sql += " WHERE estado = ?"
        p.append(estado.upper())
    return [_fila(r) for r in con.execute(sql + " ORDER BY id", p).fetchall()]


def obtener(con: sqlite3.Connection, borrador_id: int) -> dict:
    r = con.execute("SELECT * FROM borrador_factura WHERE id = ?", (borrador_id,)).fetchone()
    if r is None:
        raise ErrorBorrador("El borrador no existe")
    d = _fila(r)
    d["lectura"] = json.loads(r["lectura"] or "{}")
    d["lectura"]["borrador_id"] = r["id"]
    return d


def descartar(con: sqlite3.Connection, borrador_id: int, usuario: str = "sistema") -> None:
    b = obtener(con, borrador_id)
    if b["estado"] != "PENDIENTE":
        raise ErrorBorrador(f"El borrador ya está {b['estado'].lower()}")
    con.execute("UPDATE borrador_factura SET estado = 'DESCARTADA' WHERE id = ?", (borrador_id,))
    auditar(con, "descartar", "borrador_factura", borrador_id, b["archivo"], usuario)
    con.commit()


def marcar_registrada(con: sqlite3.Connection, borrador_id: int, factura_id: int,
                      usuario: str = "sistema", commit: bool = True) -> None:
    """La factura se registró a partir de este borrador: sale de la bandeja."""
    con.execute("UPDATE borrador_factura SET estado = 'REGISTRADA', factura_id = ? "
                "WHERE id = ? AND estado = 'PENDIENTE'", (factura_id, borrador_id))
    auditar(con, "registrar", "borrador_factura", borrador_id, f"factura {factura_id}", usuario)
    if commit:
        con.commit()


def resumen(con: sqlite3.Connection) -> dict:
    out = {e: 0 for e in ESTADOS}
    for r in con.execute("SELECT estado, COUNT(*) AS n FROM borrador_factura GROUP BY estado"):
        out[r["estado"]] = r["n"]
    return out
