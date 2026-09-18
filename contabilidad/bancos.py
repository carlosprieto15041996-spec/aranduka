"""Conciliación bancaria: importación de extractos y emparejamiento con el libro.

Flujo:
    1. `crear_cuenta_bancaria` — vincula una cuenta contable (57xx) a un banco.
    2. `importar_extracto_csv` — carga las líneas del extracto (con deduplicación).
    3. `sugerencias` / `conciliar_automatico` — empareja líneas del extracto con
       apuntes del libro mayor en la cuenta del banco (mismo importe con signo,
       fecha dentro de una ventana de días).
    4. `conciliar_manual` — emparejamiento a mano.
    5. reglas + `aplicar_reglas` — para líneas sin apunte contable (comisiones,
       intereses...), genera el asiento automáticamente y las concilia.
    6. `estado_conciliacion` — saldo del extracto vs saldo contable y partidas
       pendientes de cada lado.
"""
from __future__ import annotations

import csv
import hashlib
import re
import sqlite3
from datetime import date, datetime, timedelta

from . import asientos
from .asientos import Linea
from .db import auditar


class ErrorBanco(Exception):
    pass


# ---------------------------------------------------------------- cuentas
def crear_cuenta_bancaria(con: sqlite3.Connection, nombre: str, cuenta: str,
                          iban: str | None = None, usuario: str = "sistema") -> int:
    if con.execute("SELECT 1 FROM cuenta WHERE codigo = ?", (cuenta,)).fetchone() is None:
        raise ErrorBanco(f"La cuenta contable {cuenta} no existe")
    cur = con.execute(
        "INSERT INTO cuenta_bancaria (nombre, iban, cuenta) VALUES (?, ?, ?)",
        (nombre, iban, cuenta),
    )
    auditar(con, "crear", "cuenta_bancaria", cur.lastrowid, nombre, usuario)
    con.commit()
    return cur.lastrowid


def _cuenta_bancaria(con, cb_id):
    cb = con.execute("SELECT * FROM cuenta_bancaria WHERE id = ?", (cb_id,)).fetchone()
    if cb is None:
        raise ErrorBanco(f"Cuenta bancaria {cb_id} no existe")
    return cb


# ---------------------------------------------------------------- importación
def _num(txt: str, decimal: str) -> float:
    txt = (txt or "").strip().replace(" ", "")
    if decimal == ",":
        txt = txt.replace(".", "").replace(",", ".")
    return float(txt or 0)


def _fecha(txt: str) -> str:
    txt = txt.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(txt, fmt).date().isoformat()
        except ValueError:
            pass
    raise ErrorBanco(f"Fecha no reconocida: {txt!r}")


def _hash(fecha: str, importe: float, concepto: str, referencia: str | None,
          ocurrencia: int = 0) -> str:
    # `ocurrencia` distingue dos líneas REALES y distintas del extracto que
    # comparten fecha+importe+concepto+referencia (p. ej. dos comisiones
    # idénticas el mismo día): sin esto, la segunda choca con la primera en el
    # índice único y se descarta en silencio como si fuera un reimport.
    # ocurrencia=0 (la primera vez que aparece esa combinación en el import
    # actual) NO suma sufijo: el hash es idéntico al que ya se calculaba antes
    # de este fix, así que sigue coincidiendo con los movimientos ya
    # guardados en la base y el reimport del mismo archivo se sigue
    # detectando como duplicado. Solo la 2ª, 3ª... aparición de esa misma
    # combinación DENTRO del mismo import agrega el sufijo, para no chocar
    # con la primera.
    base = f"{fecha}|{importe:.2f}|{concepto.strip().lower()}|{(referencia or '').strip().lower()}"
    if ocurrencia:
        base += f"|{ocurrencia}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


def importar_extracto_csv(con: sqlite3.Connection, cuenta_bancaria_id: int, ruta: str,
                          *, delimiter: str = ";", decimal: str = ",",
                          col_fecha: str = "fecha", col_importe: str = "importe",
                          col_concepto: str = "concepto", col_referencia: str = "referencia",
                          col_saldo: str = "saldo", col_cargo: str | None = None,
                          col_abono: str | None = None, usuario: str = "sistema") -> dict:
    """Importa un CSV con cabecera. Devuelve {'importados', 'duplicados', 'total'}.

    Importe único en `col_importe` (negativo = cargo) o bien columnas separadas
    `col_cargo`/`col_abono`.
    """
    _cuenta_bancaria(con, cuenta_bancaria_id)
    importados = duplicados = total = 0
    vistos: dict[tuple, int] = {}
    with open(ruta, encoding="utf-8-sig", newline="") as f:
        lector = csv.DictReader(f, delimiter=delimiter)
        campos = {c.lower(): c for c in (lector.fieldnames or [])}

        def col(nombre):
            return campos.get(nombre.lower())

        for fila in lector:
            total += 1
            fecha = _fecha(fila[col(col_fecha)])
            if col_cargo and col_abono:
                cargo = _num(fila.get(col(col_cargo), "") or "0", decimal)
                abono = _num(fila.get(col(col_abono), "") or "0", decimal)
                importe = round(abono - abs(cargo), 2)
            else:
                importe = round(_num(fila[col(col_importe)], decimal), 2)
            concepto = (fila.get(col(col_concepto)) or "").strip()
            referencia = (fila.get(col(col_referencia)) or "").strip() or None
            saldo_col = col(col_saldo)
            saldo = _num(fila[saldo_col], decimal) if saldo_col and fila.get(saldo_col) else None
            clave = (fecha, round(importe, 2), concepto.strip().lower(),
                    (referencia or "").strip().lower())
            ocurrencia = vistos.get(clave, 0)
            h = _hash(fecha, importe, concepto, referencia, ocurrencia)
            try:
                con.execute(
                    "INSERT INTO movimiento_banco "
                    "(cuenta_bancaria_id, fecha, importe, concepto, referencia, saldo, hash) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (cuenta_bancaria_id, fecha, importe, concepto, referencia, saldo, h),
                )
                importados += 1
                vistos[clave] = ocurrencia + 1
            except sqlite3.IntegrityError:
                duplicados += 1
    auditar(con, "importar", "cuenta_bancaria", cuenta_bancaria_id,
            f"{importados} importados / {duplicados} duplicados", usuario)
    con.commit()
    return {"importados": importados, "duplicados": duplicados, "total": total}


_OFX_TAG_RE = re.compile(r"<(\w+)>([^<\r\n]*)")


def _parse_ofx(texto: str) -> list[dict]:
    """Extrae las transacciones <STMTTRN> de un extracto OFX 1.x (SGML, no
    XML bien formado -- los tags de valor no siempre se cierran, por eso el
    parseo es con regex y no con un parser XML)."""
    bloques = re.findall(r"<STMTTRN>(.*?)</STMTTRN>", texto, re.IGNORECASE | re.DOTALL)
    out = []
    for b in bloques:
        campos = {m.group(1).upper(): m.group(2).strip() for m in _OFX_TAG_RE.finditer(b)}
        fecha_raw = (campos.get("DTPOSTED") or "")[:8]
        if len(fecha_raw) != 8 or "TRNAMT" not in campos:
            continue
        fecha = f"{fecha_raw[0:4]}-{fecha_raw[4:6]}-{fecha_raw[6:8]}"
        try:
            importe = round(float(campos["TRNAMT"]), 2)
            date.fromisoformat(fecha)
        except ValueError:
            continue
        concepto = campos.get("NAME") or campos.get("MEMO") or ""
        out.append({"fecha": fecha, "importe": importe, "concepto": concepto,
                    "fitid": campos.get("FITID") or None})
    return out


def importar_extracto_ofx(con: sqlite3.Connection, cuenta_bancaria_id: int, ruta: str,
                          usuario: str = "sistema") -> dict:
    """Importa un extracto OFX (formato estándar que exportan los bancos que
    ofrecen banca electrónica) -- alternativa a importar_extracto_csv() para
    cuando el banco no da un CSV con columnas configurables. El FITID que
    trae cada transacción es un identificador único real dado por el banco,
    así que se usa para deduplicar en vez del hash heurístico del CSV
    (fecha+importe+concepto), que solo hace falta cuando no hay FITID."""
    _cuenta_bancaria(con, cuenta_bancaria_id)
    with open(ruta, encoding="utf-8-sig", errors="replace") as f:
        texto = f.read()
    transacciones = _parse_ofx(texto)
    if not transacciones:
        raise ErrorBanco("No se encontraron transacciones (<STMTTRN>) en el archivo OFX")
    importados = duplicados = 0
    vistos: dict[tuple, int] = {}
    for t in transacciones:
        if t["fitid"]:
            h = hashlib.sha1(f"OFX|{t['fitid']}".encode("utf-8")).hexdigest()
        else:
            clave = (t["fecha"], t["importe"], t["concepto"].strip().lower(), "")
            ocurrencia = vistos.get(clave, 0)
            h = _hash(t["fecha"], t["importe"], t["concepto"], None, ocurrencia)
            vistos[clave] = ocurrencia + 1
        try:
            con.execute(
                "INSERT INTO movimiento_banco "
                "(cuenta_bancaria_id, fecha, importe, concepto, referencia, saldo, hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cuenta_bancaria_id, t["fecha"], t["importe"], t["concepto"], t["fitid"], None, h),
            )
            importados += 1
        except sqlite3.IntegrityError:
            duplicados += 1
    auditar(con, "importar_ofx", "cuenta_bancaria", cuenta_bancaria_id,
            f"{importados} importados / {duplicados} duplicados", usuario)
    con.commit()
    return {"importados": importados, "duplicados": duplicados, "total": len(transacciones)}


# ---------------------------------------------------------------- emparejamiento
def _apuntes_libro_no_conciliados(con, cb):
    """Apuntes contables en la cuenta del banco sin conciliar. signo = debe - haber."""
    return con.execute(
        "SELECT m.id, a.fecha, m.debe - m.haber AS importe, a.concepto, a.id AS asiento_id "
        "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
        "WHERE m.cuenta = ? AND a.anulado = 0 "
        "AND m.id NOT IN (SELECT movimiento_id FROM conciliacion WHERE movimiento_id IS NOT NULL) "
        "ORDER BY a.fecha, m.id",
        (cb["cuenta"],),
    ).fetchall()


def sugerencias(con: sqlite3.Connection, cuenta_bancaria_id: int, dias: int = 4) -> list[dict]:
    cb = _cuenta_bancaria(con, cuenta_bancaria_id)
    apuntes = [dict(r) for r in _apuntes_libro_no_conciliados(con, cb)]
    pendientes = con.execute(
        "SELECT * FROM movimiento_banco WHERE cuenta_bancaria_id = ? AND estado = 'PENDIENTE' "
        "ORDER BY fecha, id", (cuenta_bancaria_id,),
    ).fetchall()
    salida = []
    for mb in pendientes:
        f_mb = date.fromisoformat(mb["fecha"])
        candidatos = [
            {**ap, "dias": abs((date.fromisoformat(ap["fecha"]) - f_mb).days)}
            for ap in apuntes
            if abs(ap["importe"] - mb["importe"]) < 0.005
            and abs((date.fromisoformat(ap["fecha"]) - f_mb).days) <= dias
        ]
        candidatos.sort(key=lambda c: c["dias"])
        salida.append({
            "movimiento_banco": dict(mb),
            "candidatos": candidatos,
        })
    return salida


def conciliar_manual(con: sqlite3.Connection, movimiento_banco_id: int,
                     movimiento_id: int, usuario: str = "sistema", nota: str | None = None) -> int:
    return _registrar_conciliacion(con, movimiento_banco_id, movimiento_id, None, "MANUAL", usuario, nota)


def _registrar_conciliacion(con, mb_id, mov_id, asiento_id, metodo, usuario, nota=None,
                            commit=True) -> int:
    mb = con.execute("SELECT * FROM movimiento_banco WHERE id = ?", (mb_id,)).fetchone()
    if mb is None:
        raise ErrorBanco(f"Movimiento de banco {mb_id} no existe")
    if mb["estado"] == "CONCILIADO":
        raise ErrorBanco("El movimiento ya está conciliado")
    if mov_id is not None:
        m = con.execute("SELECT debe - haber AS importe FROM movimiento WHERE id = ?", (mov_id,)).fetchone()
        if m is None:
            raise ErrorBanco(f"Apunte contable {mov_id} no existe")
        if abs(m["importe"] - mb["importe"]) > 0.005:
            raise ErrorBanco(
                f"Los importes no coinciden: banco {mb['importe']:.2f} vs libro {m['importe']:.2f}")
        if con.execute("SELECT 1 FROM conciliacion WHERE movimiento_id = ?", (mov_id,)).fetchone():
            raise ErrorBanco("Ese apunte contable ya está conciliado")
    try:
        cur = con.execute(
            "INSERT INTO conciliacion (movimiento_banco_id, movimiento_id, asiento_id, metodo, nota, usuario) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (mb_id, mov_id, asiento_id, metodo, nota, usuario),
        )
    except sqlite3.IntegrityError as e:
        raise ErrorBanco(f"No se pudo conciliar: {e}") from e
    con.execute("UPDATE movimiento_banco SET estado = 'CONCILIADO' WHERE id = ?", (mb_id,))
    auditar(con, "conciliar", "movimiento_banco", mb_id, f"{metodo} -> mov={mov_id}", usuario)
    if commit:
        con.commit()
    return cur.lastrowid


def conciliar_automatico(con: sqlite3.Connection, cuenta_bancaria_id: int,
                         dias: int = 4, usuario: str = "sistema") -> dict:
    """Concilia solo los emparejamientos 1:1 sin ambigüedad."""
    sugs = sugerencias(con, cuenta_bancaria_id, dias)
    # apunte contable -> nº de líneas de banco que lo reclaman
    reclamos: dict[int, int] = {}
    for s in sugs:
        for c in s["candidatos"]:
            reclamos[c["id"]] = reclamos.get(c["id"], 0) + 1

    conciliados, ambiguos = [], []
    for s in sugs:
        unicos = [c for c in s["candidatos"] if reclamos[c["id"]] == 1]
        if len(s["candidatos"]) == 1 and len(unicos) == 1:
            _registrar_conciliacion(
                con, s["movimiento_banco"]["id"], s["candidatos"][0]["id"], None, "AUTO", usuario)
            conciliados.append(s["movimiento_banco"]["id"])
        elif s["candidatos"]:
            ambiguos.append(s["movimiento_banco"]["id"])
    return {"conciliados": conciliados, "ambiguos": ambiguos,
            "sin_candidato": [s["movimiento_banco"]["id"]
                              for s in sugs if not s["candidatos"]]}


# ---------------------------------------------------------------- reglas
def crear_regla(con: sqlite3.Connection, patron: str, cuenta: str, *,
                cuenta_bancaria_id: int | None = None, signo: str | None = None,
                concepto_asiento: str | None = None, prioridad: int = 100,
                usuario: str = "sistema") -> int:
    if con.execute("SELECT 1 FROM cuenta WHERE codigo = ?", (cuenta,)).fetchone() is None:
        raise ErrorBanco(f"La cuenta {cuenta} no existe")
    if signo not in (None, "+", "-"):
        raise ErrorBanco("signo debe ser '+', '-' o None")
    cur = con.execute(
        "INSERT INTO regla_conciliacion "
        "(cuenta_bancaria_id, patron, signo, cuenta, concepto_asiento, prioridad) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (cuenta_bancaria_id, patron, signo, cuenta, concepto_asiento, prioridad),
    )
    auditar(con, "crear", "regla_conciliacion", cur.lastrowid, patron, usuario)
    con.commit()
    return cur.lastrowid


def _regla_para(con, cb_id, concepto: str, importe: float):
    reglas = con.execute(
        "SELECT * FROM regla_conciliacion WHERE activa = 1 "
        "AND (cuenta_bancaria_id IS NULL OR cuenta_bancaria_id = ?) "
        "ORDER BY prioridad, id", (cb_id,),
    ).fetchall()
    signo = "+" if importe >= 0 else "-"
    for r in reglas:
        if r["signo"] and r["signo"] != signo:
            continue
        patron = r["patron"]
        if patron.startswith("re:"):
            if re.search(patron[3:], concepto, re.IGNORECASE):
                return r
        elif patron.lower() in concepto.lower():
            return r
    return None


def aplicar_reglas(con: sqlite3.Connection, cuenta_bancaria_id: int,
                   usuario: str = "sistema") -> list[dict]:
    cb = _cuenta_bancaria(con, cuenta_bancaria_id)
    pendientes = con.execute(
        "SELECT * FROM movimiento_banco WHERE cuenta_bancaria_id = ? AND estado = 'PENDIENTE'",
        (cuenta_bancaria_id,),
    ).fetchall()
    resultado = []
    for mb in pendientes:
        r = _regla_para(con, cuenta_bancaria_id, mb["concepto"], mb["importe"])
        if r is None:
            continue
        importe = abs(mb["importe"])
        concepto = r["concepto_asiento"] or mb["concepto"][:80]
        if mb["importe"] >= 0:   # ingreso en el banco
            lineas = [Linea(cb["cuenta"], debe=importe), Linea(r["cuenta"], haber=importe)]
        else:                    # cargo en el banco
            lineas = [Linea(r["cuenta"], debe=importe), Linea(cb["cuenta"], haber=importe)]
        try:
            asiento_id = asientos.registrar(con, mb["fecha"], concepto, lineas,
                                            referencia=mb["referencia"], usuario=usuario,
                                            commit=False)
            mov = con.execute(
                "SELECT id FROM movimiento WHERE asiento_id = ? AND cuenta = ?",
                (asiento_id, cb["cuenta"]),
            ).fetchone()
            _registrar_conciliacion(con, mb["id"], mov["id"], asiento_id, "REGLA", usuario,
                                    nota=f"regla {r['id']}", commit=False)
            con.commit()
        except Exception:
            con.rollback()      # este movimiento no se pudo conciliar: seguir con el resto
            continue
        resultado.append({"movimiento_banco_id": mb["id"], "regla_id": r["id"],
                          "asiento_id": asiento_id})
    return resultado


# ---------------------------------------------------------------- estado
def deshacer_conciliacion(con: sqlite3.Connection, movimiento_banco_id: int,
                          usuario: str = "sistema") -> None:
    c = con.execute("SELECT * FROM conciliacion WHERE movimiento_banco_id = ?",
                    (movimiento_banco_id,)).fetchone()
    if c is None:
        raise ErrorBanco("El movimiento no está conciliado")
    if c["metodo"] == "REGLA" and c["asiento_id"]:
        asientos.anular(con, c["asiento_id"], usuario=usuario)
    con.execute("DELETE FROM conciliacion WHERE id = ?", (c["id"],))
    con.execute("UPDATE movimiento_banco SET estado = 'PENDIENTE' WHERE id = ?", (movimiento_banco_id,))
    auditar(con, "deshacer", "movimiento_banco", movimiento_banco_id, c["metodo"], usuario)
    con.commit()


def estado_conciliacion(con: sqlite3.Connection, cuenta_bancaria_id: int,
                        hasta: str | None = None) -> dict:
    cb = _cuenta_bancaria(con, cuenta_bancaria_id)
    tope = hasta or date.today().isoformat()

    saldo_contable = con.execute(
        "SELECT COALESCE(SUM(m.debe - m.haber), 0) AS s "
        "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
        "WHERE m.cuenta = ? AND a.anulado = 0 AND a.fecha <= ?",
        (cb["cuenta"], tope),
    ).fetchone()["s"]

    ult = con.execute(
        "SELECT saldo FROM movimiento_banco WHERE cuenta_bancaria_id = ? AND fecha <= ? "
        "AND saldo IS NOT NULL ORDER BY fecha DESC, id DESC LIMIT 1",
        (cuenta_bancaria_id, tope),
    ).fetchone()
    suma_banco = con.execute(
        "SELECT COALESCE(SUM(importe), 0) AS s FROM movimiento_banco "
        "WHERE cuenta_bancaria_id = ? AND fecha <= ?", (cuenta_bancaria_id, tope),
    ).fetchone()["s"]
    saldo_banco = ult["saldo"] if ult else suma_banco

    pend_banco = [dict(r) for r in con.execute(
        "SELECT id, fecha, importe, concepto FROM movimiento_banco "
        "WHERE cuenta_bancaria_id = ? AND estado = 'PENDIENTE' AND fecha <= ? ORDER BY fecha",
        (cuenta_bancaria_id, tope),
    ).fetchall()]
    pend_libro = [dict(r) for r in con.execute(
        "SELECT m.id, a.fecha, m.debe - m.haber AS importe, a.concepto "
        "FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
        "WHERE m.cuenta = ? AND a.anulado = 0 AND a.fecha <= ? "
        "AND m.id NOT IN (SELECT movimiento_id FROM conciliacion WHERE movimiento_id IS NOT NULL) "
        "ORDER BY a.fecha", (cb["cuenta"], tope),
    ).fetchall()]

    return {
        "cuenta_bancaria": dict(cb),
        "hasta": tope,
        "saldo_contable": round(saldo_contable, 2),
        "saldo_banco": round(saldo_banco, 2),
        "diferencia": round(saldo_contable - saldo_banco, 2),
        "pendiente_extracto": pend_banco,
        "pendiente_libro": pend_libro,
        "conciliado": abs(round(saldo_contable - saldo_banco, 2)) < 0.005
                      and not pend_banco and not pend_libro,
    }
