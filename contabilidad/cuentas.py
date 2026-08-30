"""Gestión del plan de cuentas."""
from __future__ import annotations

import sqlite3

from .db import auditar

NATURALEZAS = {"ACTIVO", "PASIVO", "PATRIMONIO", "INGRESO", "GASTO"}
# Signo del saldo "normal": +1 si aumenta al debe, -1 si aumenta al haber
SIGNO_DEBE = {"ACTIVO": 1, "GASTO": 1, "PASIVO": -1, "PATRIMONIO": -1, "INGRESO": -1}


class ErrorCuenta(Exception):
    pass


def crear(con: sqlite3.Connection, codigo: str, nombre: str, naturaleza: str,
          codigo_padre: str | None = None, imputable: bool = True,
          usuario: str = "sistema", commit: bool = True) -> None:
    naturaleza = naturaleza.upper()
    if naturaleza not in NATURALEZAS:
        raise ErrorCuenta(f"Naturaleza inválida: {naturaleza}")
    if codigo_padre:
        padre = obtener(con, codigo_padre)
        if padre is None:
            raise ErrorCuenta(f"La cuenta padre {codigo_padre} no existe")
        if padre["naturaleza"] != naturaleza:
            raise ErrorCuenta("La naturaleza debe coincidir con la de la cuenta padre")
    try:
        con.execute(
            "INSERT INTO cuenta (codigo, nombre, naturaleza, codigo_padre, imputable) "
            "VALUES (?, ?, ?, ?, ?)",
            (codigo, nombre, naturaleza, codigo_padre, int(imputable)),
        )
    except sqlite3.IntegrityError as e:
        raise ErrorCuenta(f"No se pudo crear la cuenta {codigo}: {e}") from e
    if codigo_padre:
        con.execute("UPDATE cuenta SET imputable = 0 WHERE codigo = ?", (codigo_padre,))
    auditar(con, "crear", "cuenta", codigo, nombre, usuario)
    if commit:
        con.commit()


def obtener(con: sqlite3.Connection, codigo: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM cuenta WHERE codigo = ?", (codigo,)).fetchone()


def listar(con: sqlite3.Connection, solo_activas: bool = True) -> list[sqlite3.Row]:
    sql = "SELECT * FROM cuenta"
    if solo_activas:
        sql += " WHERE activa = 1"
    sql += " ORDER BY codigo"
    return con.execute(sql).fetchall()


def cargar_plan(con: sqlite3.Connection, filas: list[tuple], usuario: str = "sistema") -> int:
    """filas: (codigo, nombre, naturaleza, codigo_padre|None). Ordenar de padres a hijos."""
    n = 0
    for codigo, nombre, naturaleza, padre in filas:
        if obtener(con, codigo) is None:
            crear(con, codigo, nombre, naturaleza, padre, usuario=usuario, commit=False)
            n += 1
    con.commit()
    return n
