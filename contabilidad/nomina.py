"""Nómina y retenciones (Paraguay). Ver `contabilidad.paraguay` para el cálculo.

Ciclo de una nómina:
    calcular()  -> CALCULADA     (líneas de devengo/deducción/aporte, sin asiento)
    contabilizar() -> CONTABILIZADA  (genera el asiento de la provisión)
    pagar()     -> PAGADA         (asiento del pago del líquido)
    anular()    -> ANULADA        (revierte los asientos)

Asiento de la provisión de nómina:
    (D) 6400 Sueldos y jornales        devengos
    (D) 6420 Aporte patronal IPS       16,5% s/ base imponible
    (H) 4760 IPS a pagar               9% obrero + 16,5% patronal
    (H) 4751 Retenciones IRP a pagar   IRP retenido
    (H) 4390 Anticipos al personal     anticipos recuperados
    (H) 4650 Remuneraciones a pagar    líquido
    (H) 4660 Retenciones al personal   otras deducciones (embargos, cuotas): se
                                       le deben a un tercero, no al empleado
"""
from __future__ import annotations

import sqlite3
from datetime import date

from . import asientos, config
from .asientos import Linea
from .db import auditar
from .paraguay import Empleado, Novedades, ParametrosPY, calcular_nomina


class ErrorNomina(Exception):
    pass


# ------------------------------------------------------------- empleados
def crear_empleado(con: sqlite3.Connection, nombre: str, salario_base: float, *,
                   ci: str | None = None, fecha_ingreso: str | None = None,
                   cargo: str | None = None, hijos: int = 0, aporta_ips: bool = True,
                   regimen_irp: bool = False, forma_pago: str = "transferencia",
                   permitir_bajo_minimo: bool = False, usuario: str = "sistema") -> int:
    if salario_base <= 0:
        raise ErrorNomina("El salario base debe ser positivo")
    minimo = config.get_float(con, "py_salario_minimo", 2_798_309)
    if salario_base < minimo and not permitir_bajo_minimo:
        raise ErrorNomina(
            f"El salario base ({salario_base:,.0f}) está por debajo del mínimo legal "
            f"({minimo:,.0f}). Si corresponde igual (jornada reducida, aprendizaje, etc.), "
            "pasá permitir_bajo_minimo=True.")
    try:
        cur = con.execute(
            "INSERT INTO empleado (ci, nombre, fecha_ingreso, cargo, salario_base, hijos, "
            "aporta_ips, regimen_irp, forma_pago) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ci, nombre, fecha_ingreso, cargo, salario_base, hijos,
             int(aporta_ips), int(regimen_irp), forma_pago),
        )
    except sqlite3.IntegrityError as e:
        raise ErrorNomina(f"CI duplicada o datos inválidos: {e}") from e
    auditar(con, "crear", "empleado", cur.lastrowid, nombre, usuario)
    con.commit()
    return cur.lastrowid


def obtener_empleado(con: sqlite3.Connection, empleado_id: int) -> sqlite3.Row:
    e = con.execute("SELECT * FROM empleado WHERE id = ?", (empleado_id,)).fetchone()
    if e is None:
        raise ErrorNomina(f"Empleado {empleado_id} no existe")
    return e


def listar_empleados(con: sqlite3.Connection, solo_activos: bool = True) -> list[dict]:
    sql = "SELECT * FROM empleado"
    if solo_activos:
        sql += " WHERE activo = 1"
    return [dict(r) for r in con.execute(sql + " ORDER BY nombre")]


# ------------------------------------------------------------- cálculo
def calcular(con: sqlite3.Connection, empleado_id: int, periodo: str, fecha_pago: str,
            novedades: Novedades | dict | None = None, usuario: str = "sistema") -> int:
    # NOTA: solo MENSUAL por ahora -- soportar QUINCENAL además exige ampliar
    # el CHECK(tipo IN (...)) de la tabla `nomina`, que ya existe desde la
    # creación de la base en instalaciones reales (a diferencia de un CHECK
    # agregado después, esto requeriría reconstruir la tabla en SQLite y
    # tocar el constraint en PostgreSQL) -- se deja pendiente como una
    # migración de esquema aparte, deliberada, no como parte de este lote.
    e = obtener_empleado(con, empleado_id)
    if con.execute("SELECT 1 FROM nomina WHERE empleado_id = ? AND periodo = ?",
                   (empleado_id, periodo)).fetchone():
        raise ErrorNomina(f"Ya existe una nómina de {e['nombre']} para {periodo}")
    try:
        date.fromisoformat(fecha_pago)
    except ValueError as ex:
        raise ErrorNomina(f"Fecha de pago inválida: {fecha_pago}") from ex

    nov = novedades or Novedades()
    if isinstance(nov, dict):
        nov = Novedades(**nov)
    par = ParametrosPY.desde_db(con)
    emp = Empleado(salario_base=e["salario_base"], hijos=e["hijos"],
                   aporta_ips=bool(e["aporta_ips"]), regimen_irp=bool(e["regimen_irp"]))
    r = calcular_nomina(emp, nov, par)

    cur = con.execute(
        "INSERT INTO nomina (empleado_id, periodo, fecha_pago, dias_trabajados, "
        "total_devengado, total_deducciones, liquido, aporte_patronal, tipo) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'MENSUAL')",
        (empleado_id, periodo, fecha_pago, nov.dias_trabajados,
         r["total_devengado"], r["total_deducciones"], r["liquido"], r["aporte_patronal"]),
    )
    nomina_id = cur.lastrowid
    con.executemany(
        "INSERT INTO nomina_linea (nomina_id, codigo, concepto, tipo, base, cantidad, "
        "importe, cuenta, imponible_ips) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(nomina_id, l["codigo"], l["concepto"], l["tipo"], l["base"], l["cantidad"],
          l["importe"], l["cuenta"], l["imponible_ips"]) for l in r["lineas"]],
    )
    auditar(con, "calcular", "nomina", nomina_id, f"{e['nombre']} {periodo}", usuario)
    con.commit()
    return nomina_id


def _nomina(con, nomina_id) -> sqlite3.Row:
    n = con.execute("SELECT * FROM nomina WHERE id = ?", (nomina_id,)).fetchone()
    if n is None:
        raise ErrorNomina(f"Nómina {nomina_id} no existe")
    return n


def recibo(con: sqlite3.Connection, nomina_id: int) -> dict:
    n = _nomina(con, nomina_id)
    e = obtener_empleado(con, n["empleado_id"])
    lineas = [dict(r) for r in con.execute(
        "SELECT codigo, concepto, tipo, base, cantidad, importe, cuenta "
        "FROM nomina_linea WHERE nomina_id = ? ORDER BY id", (nomina_id,))]
    return {"nomina": dict(n), "empleado": dict(e), "lineas": lineas,
            "moneda": config.get(con, "moneda", "PYG")}


# ------------------------------------------------------------- contabilización
def contabilizar(con: sqlite3.Connection, nomina_id: int, fecha: str | None = None,
                 usuario: str = "sistema") -> int:
    n = _nomina(con, nomina_id)
    if n["estado"] != "CALCULADA":
        raise ErrorNomina(f"La nómina está en estado {n['estado']}, no se puede contabilizar")
    e = obtener_empleado(con, n["empleado_id"])
    fecha = fecha or n["fecha_pago"]

    debe: dict[str, float] = {}
    haber: dict[str, float] = {}
    for l in con.execute("SELECT tipo, importe, cuenta FROM nomina_linea WHERE nomina_id = ?",
                         (nomina_id,)):
        if l["tipo"] == "DEVENGO":
            debe[l["cuenta"]] = debe.get(l["cuenta"], 0) + l["importe"]
        elif l["tipo"] == "APORTE_PATRONAL":
            debe[l["cuenta"]] = debe.get(l["cuenta"], 0) + l["importe"]
        else:  # DEDUCCION
            haber[l["cuenta"]] = haber.get(l["cuenta"], 0) + l["importe"]
    haber["4760"] = haber.get("4760", 0) + n["aporte_patronal"]
    haber["4650"] = haber.get("4650", 0) + n["liquido"]

    lineas = ([Linea(c, debe=round(v, 2)) for c, v in debe.items() if v] +
              [Linea(c, haber=round(v, 2)) for c, v in haber.items() if v])
    concepto = f"Nómina {n['periodo']} - {e['nombre']}"
    try:
        asiento_id = asientos.registrar(con, fecha, concepto, lineas,
                                        referencia=f"NOM-{nomina_id}", usuario=usuario,
                                        commit=False)
        con.execute("UPDATE nomina SET estado = 'CONTABILIZADA', asiento_id = ? WHERE id = ?",
                    (asiento_id, nomina_id))
        auditar(con, "contabilizar", "nomina", nomina_id, f"asiento {asiento_id}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return asiento_id


def pagar(con: sqlite3.Connection, nomina_id: int, fecha: str, *,
          cuenta_tesoreria: str = "5720", usuario: str = "sistema") -> int:
    n = _nomina(con, nomina_id)
    if n["estado"] != "CONTABILIZADA":
        raise ErrorNomina("Solo se puede pagar una nómina contabilizada")
    e = obtener_empleado(con, n["empleado_id"])
    try:
        asiento_id = asientos.registrar(
            con, fecha, f"Pago nómina {n['periodo']} - {e['nombre']}",
            [Linea("4650", debe=n["liquido"]), Linea(cuenta_tesoreria, haber=n["liquido"])],
            referencia=f"NOM-{nomina_id}", usuario=usuario, commit=False)
        con.execute("UPDATE nomina SET estado = 'PAGADA', asiento_pago_id = ? WHERE id = ?",
                    (asiento_id, nomina_id))
        auditar(con, "pagar", "nomina", nomina_id, f"asiento {asiento_id}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return asiento_id


def anular(con: sqlite3.Connection, nomina_id: int, fecha: str | None = None,
           usuario: str = "sistema") -> None:
    n = _nomina(con, nomina_id)
    if n["estado"] == "ANULADA":
        raise ErrorNomina("La nómina ya está anulada")
    try:
        for col in ("asiento_pago_id", "asiento_id"):
            if not n[col]:
                continue
            a = con.execute("SELECT anulado FROM asiento WHERE id = ?", (n[col],)).fetchone()
            if a is None or a["anulado"]:
                continue        # ya revertido a mano: nada que hacer
            try:
                asientos.anular(con, n[col], fecha, usuario=usuario, commit=False)
            except asientos.ErrorAsiento as ex:
                # antes se tragaba el error (p. ej. período cerrado) y la nómina
                # quedaba ANULADA con su asiento todavía vigente
                raise ErrorNomina(f"No se pudo revertir el asiento: {ex}") from ex
        con.execute("UPDATE nomina SET estado = 'ANULADA' WHERE id = ?", (nomina_id,))
        auditar(con, "anular", "nomina", nomina_id, n["periodo"], usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise


# ------------------------------------------------------------- liquidación masiva
def resumen_mes(con: sqlite3.Connection, periodo: str) -> dict:
    """Vista previa de la liquidación del mes: quién ya tiene nómina calculada
    para `periodo` y quién falta, sin crear nada."""
    filas = []
    for e in listar_empleados(con, solo_activos=True):
        n = con.execute("SELECT id, estado FROM nomina WHERE empleado_id = ? AND periodo = ?",
                        (e["id"], periodo)).fetchone()
        filas.append({"empleado_id": e["id"], "nombre": e["nombre"],
                      "calculada": n is not None,
                      "nomina_id": n["id"] if n else None,
                      "estado": n["estado"] if n else None})
    return {"periodo": periodo, "empleados": filas,
            "pendientes": sum(1 for f in filas if not f["calculada"])}


def calcular_mes(con: sqlite3.Connection, periodo: str, fecha_pago: str, *,
                 novedades_por_empleado: dict[int, dict] | None = None,
                 usuario: str = "sistema") -> dict:
    """Calcula la nómina de `periodo` para todos los empleados activos que
    todavía no la tienen. `novedades_por_empleado` (opcional) mapea
    empleado_id -> novedades específicas de ese empleado (horas extra,
    anticipos, etc.); el resto usa novedades por defecto (30 días, sin extras)."""
    novedades_por_empleado = novedades_por_empleado or {}
    creados, omitidos, errores = 0, 0, []
    for e in listar_empleados(con, solo_activos=True):
        if con.execute("SELECT 1 FROM nomina WHERE empleado_id = ? AND periodo = ?",
                       (e["id"], periodo)).fetchone():
            omitidos += 1
            continue
        try:
            calcular(con, e["id"], periodo, fecha_pago,
                    novedades_por_empleado.get(e["id"]), usuario=usuario)
            creados += 1
        except ErrorNomina as ex:
            errores.append({"empleado_id": e["id"], "nombre": e["nombre"], "error": str(ex)})
    return {"periodo": periodo, "creados": creados, "omitidos": omitidos, "errores": errores}


def contabilizar_mes(con: sqlite3.Connection, periodo: str, fecha: str | None = None,
                     usuario: str = "sistema") -> dict:
    """Contabiliza todas las nóminas CALCULADAS de `periodo`."""
    ids = [r["id"] for r in con.execute(
        "SELECT id FROM nomina WHERE periodo = ? AND estado = 'CALCULADA'", (periodo,))]
    contabilizadas, errores = 0, []
    for nid in ids:
        try:
            contabilizar(con, nid, fecha, usuario=usuario)
            contabilizadas += 1
        except (ErrorNomina, asientos.ErrorAsiento) as ex:
            errores.append({"nomina_id": nid, "error": str(ex)})
    return {"periodo": periodo, "contabilizadas": contabilizadas, "errores": errores}


def pagar_mes(con: sqlite3.Connection, periodo: str, fecha: str, *,
             cuenta_tesoreria: str = "5720", usuario: str = "sistema") -> dict:
    """Paga todas las nóminas CONTABILIZADAS de `periodo`."""
    ids = [r["id"] for r in con.execute(
        "SELECT id FROM nomina WHERE periodo = ? AND estado = 'CONTABILIZADA'", (periodo,))]
    pagadas, errores = 0, []
    for nid in ids:
        try:
            pagar(con, nid, fecha, cuenta_tesoreria=cuenta_tesoreria, usuario=usuario)
            pagadas += 1
        except (ErrorNomina, asientos.ErrorAsiento) as ex:
            errores.append({"nomina_id": nid, "error": str(ex)})
    return {"periodo": periodo, "pagadas": pagadas, "errores": errores}


# ------------------------------------------------------------- aguinaldo
def calcular_aguinaldo(con: sqlite3.Connection, empleado_id: int, anio: int,
                       fecha_pago: str, usuario: str = "sistema") -> int:
    """Aguinaldo = 1/12 de la remuneración devengada en el año (art. 243 CT).

    No está sujeto a aporte IPS y está exento de IRP dentro del límite legal.
    """
    e = obtener_empleado(con, empleado_id)
    periodo = f"{anio}-AGUINALDO"
    if con.execute("SELECT 1 FROM nomina WHERE empleado_id = ? AND periodo = ?",
                   (empleado_id, periodo)).fetchone():
        raise ErrorNomina(f"Ya existe el aguinaldo {anio} de {e['nombre']}")
    base = con.execute(
        "SELECT COALESCE(SUM(total_devengado), 0) AS s FROM nomina "
        "WHERE empleado_id = ? AND tipo = 'MENSUAL' AND estado != 'ANULADA' "
        "AND periodo LIKE ?", (empleado_id, f"{anio}-%"),
    ).fetchone()["s"]
    importe = int(round(base / 12))
    if importe <= 0:
        raise ErrorNomina("No hay remuneraciones registradas en el año para calcular el aguinaldo")

    cur = con.execute(
        "INSERT INTO nomina (empleado_id, periodo, fecha_pago, dias_trabajados, "
        "total_devengado, total_deducciones, liquido, aporte_patronal, tipo) "
        "VALUES (?, ?, ?, 0, ?, 0, ?, 0, 'AGUINALDO')",
        (empleado_id, periodo, fecha_pago, importe, importe),
    )
    nomina_id = cur.lastrowid
    con.execute(
        "INSERT INTO nomina_linea (nomina_id, codigo, concepto, tipo, base, cantidad, "
        "importe, cuenta, imponible_ips) VALUES (?, 'AGU', ?, 'DEVENGO', ?, NULL, ?, '6410', 0)",
        (nomina_id, f"Aguinaldo {anio}", base, importe),
    )
    auditar(con, "calcular", "nomina", nomina_id, f"aguinaldo {anio} {e['nombre']}", usuario)
    con.commit()
    return nomina_id


def resumen_aguinaldo(con: sqlite3.Connection, anio: int) -> dict:
    """Vista previa del aguinaldo del año: base devengada y 1/12 por empleado,
    sin crear nada. Marca cuáles ya están generados."""
    periodo = f"{anio}-AGUINALDO"
    filas = []
    total = 0
    for e in listar_empleados(con, solo_activos=True):
        base = con.execute(
            "SELECT COALESCE(SUM(total_devengado), 0) AS s FROM nomina "
            "WHERE empleado_id = ? AND tipo = 'MENSUAL' AND estado != 'ANULADA' "
            "AND periodo LIKE ?", (e["id"], f"{anio}-%")).fetchone()["s"]
        imp = int(round(base / 12))
        ya = con.execute("SELECT 1 FROM nomina WHERE empleado_id = ? AND periodo = ?",
                         (e["id"], periodo)).fetchone() is not None
        total += imp
        filas.append({"empleado_id": e["id"], "nombre": e["nombre"],
                      "base_anual": int(base), "aguinaldo": imp, "generado": ya})
    return {"anio": anio, "empleados": filas, "total": total,
            "pendientes": sum(1 for f in filas if not f["generado"] and f["aguinaldo"] > 0)}


def generar_aguinaldos(con: sqlite3.Connection, anio: int, fecha_pago: str,
                       usuario: str = "sistema") -> dict:
    """Genera el aguinaldo de todos los empleados activos que aún no lo tienen."""
    creados, omitidos = 0, 0
    for e in listar_empleados(con, solo_activos=True):
        try:
            calcular_aguinaldo(con, e["id"], anio, fecha_pago, usuario=usuario)
            creados += 1
        except ErrorNomina:
            omitidos += 1
    return {"anio": anio, "creados": creados, "omitidos": omitidos}


# ------------------------------------------------------------- reportes
def libro_sueldos(con: sqlite3.Connection, periodo: str) -> dict:
    filas = [dict(r) for r in con.execute(
        "SELECT n.id, e.ci, e.nombre, e.cargo, n.dias_trabajados, n.total_devengado, "
        "n.total_deducciones, n.liquido, n.aporte_patronal, n.estado "
        "FROM nomina n JOIN empleado e ON e.id = n.empleado_id "
        "WHERE n.periodo = ? AND n.estado != 'ANULADA' ORDER BY e.nombre", (periodo,))]
    tot = {k: round(sum(f[k] for f in filas), 2)
           for k in ("total_devengado", "total_deducciones", "liquido", "aporte_patronal")}
    return {"periodo": periodo, "empleados": filas, "totales": tot}


def planilla_ips(con: sqlite3.Connection, periodo: str) -> dict:
    filas = []
    tot_base = tot_obrero = tot_patronal = 0.0
    for r in con.execute(
        "SELECT n.id, e.ci, e.nombre FROM nomina n JOIN empleado e ON e.id = n.empleado_id "
        "WHERE n.periodo = ? AND n.tipo = 'MENSUAL' AND n.estado != 'ANULADA' ORDER BY e.nombre",
        (periodo,),
    ):
        base = con.execute(
            "SELECT COALESCE(SUM(importe), 0) AS s FROM nomina_linea "
            "WHERE nomina_id = ? AND tipo = 'DEVENGO' AND imponible_ips = 1", (r["id"],),
        ).fetchone()["s"]
        obrero = con.execute(
            "SELECT COALESCE(SUM(importe), 0) AS s FROM nomina_linea "
            "WHERE nomina_id = ? AND codigo = 'IPS-O'", (r["id"],)).fetchone()["s"]
        patronal = con.execute(
            "SELECT COALESCE(SUM(importe), 0) AS s FROM nomina_linea "
            "WHERE nomina_id = ? AND codigo = 'IPS-P'", (r["id"],)).fetchone()["s"]
        filas.append({"ci": r["ci"], "nombre": r["nombre"], "base_imponible": round(base, 2),
                      "aporte_obrero": round(obrero, 2), "aporte_patronal": round(patronal, 2)})
        tot_base += base
        tot_obrero += obrero
        tot_patronal += patronal
    return {"periodo": periodo, "empleados": filas,
            "total_base": round(tot_base, 2), "total_obrero": round(tot_obrero, 2),
            "total_patronal": round(tot_patronal, 2),
            "total_a_ingresar": round(tot_obrero + tot_patronal, 2)}
