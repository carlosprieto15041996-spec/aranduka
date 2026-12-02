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
          usuario: str = "sistema", commit: bool = True, codigo_py: str | None = None) -> None:
    naturaleza = naturaleza.upper()
    if naturaleza not in NATURALEZAS:
        raise ErrorCuenta(f"Naturaleza inválida: {naturaleza}")
    if codigo_padre:
        padre = obtener(con, codigo_padre)
        if padre is None:
            raise ErrorCuenta(f"La cuenta padre {codigo_padre} no existe")
        if padre["naturaleza"] != naturaleza:
            raise ErrorCuenta("La naturaleza debe coincidir con la de la cuenta padre")
    if codigo_py is None:
        from .plan_base import CODIGO_PY
        codigo_py = CODIGO_PY.get(codigo)
    codigo_py = _validar_codigo_py(con, codigo_py)
    if codigo_py and codigo_py.split(".")[0] != _PRIMER_DIGITO_PY[naturaleza]:
        raise ErrorCuenta(f"Una cuenta de {naturaleza.lower()} va en el rubro "
                          f"{_PRIMER_DIGITO_PY[naturaleza]} de la numeración paraguaya")
    try:
        con.execute(
            "INSERT INTO cuenta (codigo, nombre, naturaleza, codigo_padre, imputable, codigo_py) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (codigo, nombre, naturaleza, codigo_padre, int(imputable), codigo_py),
        )
    except sqlite3.IntegrityError as e:
        raise ErrorCuenta(f"No se pudo crear la cuenta {codigo}: {e}") from e
    if codigo_padre:
        con.execute("UPDATE cuenta SET imputable = 0 WHERE codigo = ?", (codigo_padre,))
    auditar(con, "crear", "cuenta", codigo, nombre, usuario)
    if commit:
        con.commit()


_PRIMER_DIGITO_PY = {"ACTIVO": "1", "PASIVO": "2", "PATRIMONIO": "3", "INGRESO": "4", "GASTO": "5"}


def _validar_codigo_py(con, codigo_py: str | None, excepto: str | None = None) -> str | None:
    """Formato 1.01.01.001 (dígitos separados por punto) y sin repetir en el plan."""
    v = (codigo_py or "").strip()
    if not v:
        return None
    if not all(p.isdigit() for p in v.split(".")):
        raise ErrorCuenta(f"Código paraguayo inválido: {v} (usar dígitos y puntos, p. ej. 1.01.01.001)")
    otra = con.execute("SELECT codigo FROM cuenta WHERE codigo_py = ? AND codigo <> ?",
                       (v, excepto or "")).fetchone()
    if otra:
        raise ErrorCuenta(f"El código {v} ya lo usa la cuenta {otra[0]}")
    return v


def cambiar_codigo_py(con: sqlite3.Connection, codigo: str, codigo_py: str | None,
                      usuario: str = "sistema") -> None:
    """Cambia la numeración paraguaya que se muestra (no toca asientos: el código
    interno sigue igual). Debe empezar con el rubro de su naturaleza (1 a 5)."""
    c = obtener(con, codigo)
    if c is None:
        raise ErrorCuenta(f"La cuenta {codigo} no existe")
    v = _validar_codigo_py(con, codigo_py, excepto=codigo)
    if v and v.split(".")[0] != _PRIMER_DIGITO_PY[c["naturaleza"]]:
        raise ErrorCuenta(f"Una cuenta de {c['naturaleza'].lower()} va en el rubro "
                          f"{_PRIMER_DIGITO_PY[c['naturaleza']]}")
    con.execute("UPDATE cuenta SET codigo_py = ? WHERE codigo = ?", (v, codigo))
    auditar(con, "codigo_py", "cuenta", codigo, v or "(sin código PY)", usuario)
    con.commit()


def obtener(con: sqlite3.Connection, codigo: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM cuenta WHERE codigo = ?", (codigo,)).fetchone()


def listar(con: sqlite3.Connection, solo_activas: bool = True) -> list[sqlite3.Row]:
    sql = "SELECT * FROM cuenta"
    if solo_activas:
        sql += " WHERE activa = 1"
    sql += " ORDER BY COALESCE(codigo_py, codigo), codigo"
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
