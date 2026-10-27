"""Registro de asientos con validación de partida doble."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from .db import auditar

CENTIMO = 0.005  # tolerancia de redondeo


class ErrorAsiento(Exception):
    pass


@dataclass
class Linea:
    cuenta: str
    debe: float = 0.0
    haber: float = 0.0
    detalle: str | None = None
    centro: str | None = None      # código de centro de costo (opcional)


def _ejercicio_de(con: sqlite3.Connection, fecha: str) -> int:
    fila = con.execute(
        "SELECT id FROM ejercicio WHERE ? BETWEEN fecha_ini AND fecha_fin", (fecha,)
    ).fetchone()
    if fila is None:
        raise ErrorAsiento(f"No hay ejercicio contable abierto para la fecha {fecha}")
    return fila["id"]


def verificar_ejercicio_abierto(con: sqlite3.Connection, fecha: str, que: str = "modificar") -> None:
    """Lo registrado en un ejercicio cerrado no se toca: anular, borrar o
    reimputar cambiaría balances que ya se cerraron (y quizá se presentaron)."""
    try:
        anio = int(str(fecha)[:4])
    except ValueError:
        return
    r = con.execute("SELECT cerrado FROM ejercicio WHERE anio = ?", (anio,)).fetchone()
    if r and r["cerrado"]:
        raise ErrorAsiento(f"El ejercicio {anio} está cerrado: no se puede {que} lo registrado en él. "
                           f"Hacé un asiento de ajuste en el ejercicio abierto.")


def verificar_iva_abierto(con: sqlite3.Connection, fecha: str, que: str = "modificar") -> None:
    """Un comprobante de un mes con la declaración de IVA confirmada no se toca
    hasta reabrir ese período (si no, el libro IVA deja de coincidir con lo presentado)."""
    periodo = str(fecha)[:7]
    try:
        r = con.execute("SELECT 1 FROM declaracion_iva WHERE periodo = ? AND confirmado = 1",
                        (periodo,)).fetchone()
    except Exception:       # base vieja sin la tabla
        r = None
    if r:
        raise ErrorAsiento(f"El IVA de {periodo} ya está confirmado: para {que} un comprobante de ese mes, "
                           f"primero reabrí el período en Fiscal y cierre.")


def asegurar_ejercicio(con: sqlite3.Connection, anio: int, commit: bool = True) -> int:
    fila = con.execute("SELECT id FROM ejercicio WHERE anio = ?", (anio,)).fetchone()
    if fila:
        return fila["id"]
    cur = con.execute(
        "INSERT INTO ejercicio (anio, fecha_ini, fecha_fin) VALUES (?, ?, ?)",
        (anio, f"{anio}-01-01", f"{anio}-12-31"),
    )
    if commit:
        con.commit()
    return cur.lastrowid


def registrar(con: sqlite3.Connection, fecha: str, concepto: str,
              lineas: list[Linea | dict], referencia: str | None = None,
              usuario: str = "sistema", abrir_ejercicio: bool = False,
              commit: bool = True) -> int:
    lineas = [Linea(**l) if isinstance(l, dict) else l for l in lineas]
    if len(lineas) < 2:
        raise ErrorAsiento("Un asiento necesita al menos dos líneas")

    try:
        date.fromisoformat(fecha)
    except ValueError as e:
        raise ErrorAsiento(f"Fecha inválida: {fecha}") from e

    # el cuadre se valida sobre el MISMO valor redondeado que se va a
    # persistir por línea (abajo, en el INSERT) — validar sobre la suma cruda
    # sin redondear cada línea antes podía pasar el chequeo (p. ej. dos líneas
    # de 1.005 + una de 2.01: la suma cruda cuadra) y aun así grabar un
    # asiento descuadrado en la base (round(1.005,2)+round(1.005,2) = 2.0,
    # no 2.01)
    total_debe = round(sum(round(l.debe, 2) for l in lineas), 2)
    total_haber = round(sum(round(l.haber, 2) for l in lineas), 2)
    if abs(total_debe - total_haber) > CENTIMO:
        raise ErrorAsiento(
            f"El asiento no cuadra: debe={total_debe:.2f} haber={total_haber:.2f}"
        )
    if total_debe == 0:
        raise ErrorAsiento("El asiento no puede ser por importe cero")

    for l in lineas:
        if l.debe == 0 and l.haber == 0:
            raise ErrorAsiento(f"Línea sin importe en la cuenta {l.cuenta}")
        if l.debe < 0 or l.haber < 0:
            raise ErrorAsiento(f"Importe negativo en la cuenta {l.cuenta}: "
                               "debe/haber no pueden ser negativos (para revertir, "
                               "invertí de qué lado va el importe, no le pongas signo)")
        c = con.execute("SELECT imputable, activa FROM cuenta WHERE codigo = ?",
                        (l.cuenta,)).fetchone()
        if c is None:
            raise ErrorAsiento(f"La cuenta {l.cuenta} no existe")
        if not c["activa"]:
            raise ErrorAsiento(f"La cuenta {l.cuenta} está inactiva")
        if not c["imputable"]:
            raise ErrorAsiento(f"La cuenta {l.cuenta} es de agrupación, no admite asientos")

    if abrir_ejercicio:
        try:
            date.fromisoformat(fecha)
            # respeta el commit=False del caller: si esto comitea siempre,
            # confirma de paso todo lo que el caller ya insertó en la misma
            # transacción antes de llegar acá (p. ej. el DELETE de
            # facturas._limpiar_documento_huerfano), rompiendo la garantía de
            # "entra entera o no entra" en la primera factura/nota de un año
            asegurar_ejercicio(con, int(fecha[:4]), commit=commit)
        except (ValueError, TypeError):
            pass
    ejercicio_id = _ejercicio_de(con, fecha)
    if con.execute("SELECT cerrado FROM ejercicio WHERE id = ?", (ejercicio_id,)).fetchone()["cerrado"]:
        raise ErrorAsiento("El ejercicio está cerrado")

    cur = con.execute(
        "INSERT INTO asiento (ejercicio_id, fecha, concepto, referencia, creado_por) "
        "VALUES (?, ?, ?, ?, ?)",
        (ejercicio_id, fecha, concepto, referencia, usuario),
    )
    asiento_id = cur.lastrowid
    con.executemany(
        "INSERT INTO movimiento (asiento_id, cuenta, debe, haber, detalle, centro_costo) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [(asiento_id, l.cuenta, round(l.debe, 2), round(l.haber, 2), l.detalle, l.centro)
         for l in lineas],
    )
    auditar(con, "registrar", "asiento", asiento_id, concepto, usuario)
    if commit:
        con.commit()
    return asiento_id


def obtener(con: sqlite3.Connection, asiento_id: int) -> dict | None:
    cab = con.execute("SELECT * FROM asiento WHERE id = ?", (asiento_id,)).fetchone()
    if cab is None:
        return None
    movs = con.execute(
        "SELECT m.cuenta, c.nombre AS cuenta_nombre, m.debe, m.haber, m.detalle, m.centro_costo "
        "FROM movimiento m JOIN cuenta c ON c.codigo = m.cuenta "
        "WHERE m.asiento_id = ? ORDER BY m.id",
        (asiento_id,),
    ).fetchall()
    return {**dict(cab), "movimientos": [dict(m) for m in movs]}


def anular(con: sqlite3.Connection, asiento_id: int, fecha: str | None = None,
           usuario: str = "sistema", commit: bool = True) -> int:
    original = obtener(con, asiento_id)
    if original is None:
        raise ErrorAsiento(f"El asiento {asiento_id} no existe")
    if original["anulado"]:
        raise ErrorAsiento("El asiento ya está anulado")
    # anular marca el original como anulado=1: aunque la reversión vaya fechada
    # en el año siguiente, el asiento desaparece de los saldos del año cerrado
    verificar_ejercicio_abierto(con, original["fecha"], "anular")
    inverso = [
        Linea(cuenta=m["cuenta"], debe=m["haber"], haber=m["debe"], detalle=m["detalle"],
              centro=m.get("centro_costo"))
        for m in original["movimientos"]
    ]
    nuevo_id = registrar(
        con, fecha or original["fecha"],
        f"Anulación asiento {asiento_id}: {original['concepto']}",
        inverso, referencia=original["referencia"], usuario=usuario, commit=False,
    )
    con.execute("UPDATE asiento SET anulado = 1, anula_a = ? WHERE id = ?", (nuevo_id, asiento_id))
    con.execute("UPDATE asiento SET anulado = 1 WHERE id = ?", (nuevo_id,))
    auditar(con, "anular", "asiento", asiento_id, f"inverso={nuevo_id}", usuario)
    if commit:
        con.commit()
    return nuevo_id


def eliminar_huerfano(con: sqlite3.Connection, asiento_id: int,
                      usuario: str = "sistema", *, commit: bool = True) -> None:
    """Borra un asiento que quedó suelto: sin factura, nota, cobro/pago ni retención
    que lo apunten. Sirve para limpiar los que dejó un borrado a medias."""
    if obtener(con, asiento_id) is None:
        raise ErrorAsiento(f"El asiento {asiento_id} no existe")
    refs = [
        ("factura", "SELECT 1 FROM factura WHERE asiento_id = ?"),
        ("nota", "SELECT 1 FROM nota WHERE asiento_id = ?"),
        ("documento", "SELECT 1 FROM documento WHERE asiento_id = ?"),
        ("aplicacion", "SELECT 1 FROM aplicacion WHERE asiento_id = ?"),
        ("retención", "SELECT 1 FROM retencion WHERE asiento_id = ?"),
        ("anulación", "SELECT 1 FROM asiento WHERE anula_a = ?"),
    ]
    for nombre, sql in refs:
        try:
            if con.execute(sql, (asiento_id,)).fetchone():
                raise ErrorAsiento(f"El asiento {asiento_id} está en uso ({nombre}); no se puede borrar suelto")
        except ErrorAsiento:
            raise
        except Exception:
            pass  # la tabla puede no existir en esta base
    con.execute("DELETE FROM movimiento WHERE asiento_id = ?", (asiento_id,))
    con.execute("DELETE FROM asiento WHERE id = ?", (asiento_id,))
    auditar(con, "eliminar_huerfano", "asiento", asiento_id, None, usuario)
    if commit:
        con.commit()


def listar(con: sqlite3.Connection, ejercicio_anio: int | None = None,
           incluir_anulados: bool = True) -> list[dict]:
    sql = ("SELECT a.* FROM asiento a JOIN ejercicio e ON e.id = a.ejercicio_id WHERE 1=1")
    params: list = []
    if ejercicio_anio is not None:
        sql += " AND e.anio = ?"
        params.append(ejercicio_anio)
    if not incluir_anulados:
        sql += " AND a.anulado = 0"
    sql += " ORDER BY a.fecha, a.id"
    return [dict(r) for r in con.execute(sql, params).fetchall()]
