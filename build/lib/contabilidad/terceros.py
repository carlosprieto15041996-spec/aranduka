"""Sublibros de clientes y proveedores."""
from __future__ import annotations

import sqlite3

from .db import auditar

TIPOS = {"CLIENTE", "PROVEEDOR"}
CUENTA_CONTROL = {"CLIENTE": "4300", "PROVEEDOR": "4000"}


class ErrorTercero(Exception):
    pass


def crear(con: sqlite3.Connection, tipo: str, nombre: str, nif: str | None = None,
          email: str | None = None, cuenta: str | None = None, dias_pago: int = 30,
          usuario: str = "sistema") -> int:
    tipo = tipo.upper()
    if tipo not in TIPOS:
        raise ErrorTercero(f"Tipo inválido: {tipo}")
    cuenta = cuenta or CUENTA_CONTROL[tipo]
    if con.execute("SELECT 1 FROM cuenta WHERE codigo = ?", (cuenta,)).fetchone() is None:
        raise ErrorTercero(f"La cuenta de control {cuenta} no existe")
    try:
        cur = con.execute(
            "INSERT INTO tercero (tipo, nombre, nif, email, cuenta, dias_pago) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (tipo, nombre, nif, email, cuenta, dias_pago),
        )
    except sqlite3.IntegrityError as e:
        raise ErrorTercero(f"No se pudo crear el tercero: {e}") from e
    auditar(con, "crear", "tercero", cur.lastrowid, f"{tipo} {nombre}", usuario)
    con.commit()
    return cur.lastrowid


def obtener(con: sqlite3.Connection, tercero_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM tercero WHERE id = ?", (tercero_id,)).fetchone()


def listar(con: sqlite3.Connection, tipo: str | None = None,
           solo_activos: bool = True) -> list[dict]:
    sql, params = "SELECT * FROM tercero WHERE 1=1", []
    if tipo:
        sql += " AND tipo = ?"
        params.append(tipo.upper())
    if solo_activos:
        sql += " AND activo = 1"
    sql += " ORDER BY tipo, nombre"
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def saldo(con: sqlite3.Connection, tercero_id: int) -> float:
    """Saldo pendiente del tercero (positivo = nos deben / debemos)."""
    fila = con.execute(
        "SELECT COALESCE(SUM(d.importe - COALESCE(a.aplicado, 0)), 0) AS s "
        "FROM documento d "
        "LEFT JOIN (SELECT documento_id, SUM(importe) AS aplicado FROM aplicacion GROUP BY documento_id) a "
        "  ON a.documento_id = d.id "
        "WHERE d.tercero_id = ? AND d.estado NOT IN ('SALDADO','ANULADO')",
        (tercero_id,),
    ).fetchone()
    return round(fila["s"] or 0.0, 2)


def estado_cuenta(con: sqlite3.Connection, tercero_id: int) -> dict:
    t = obtener(con, tercero_id)
    if t is None:
        raise ErrorTercero(f"Tercero {tercero_id} no existe")
    docs = con.execute(
        "SELECT d.*, COALESCE(a.aplicado, 0) AS aplicado, "
        "d.importe - COALESCE(a.aplicado, 0) AS pendiente "
        "FROM documento d "
        "LEFT JOIN (SELECT documento_id, SUM(importe) AS aplicado FROM aplicacion GROUP BY documento_id) a "
        "  ON a.documento_id = d.id "
        "WHERE d.tercero_id = ? ORDER BY d.fecha, d.id",
        (tercero_id,),
    ).fetchall()
    return {
        "tercero": dict(t),
        "documentos": [dict(d) for d in docs],
        "saldo": saldo(con, tercero_id),
    }
