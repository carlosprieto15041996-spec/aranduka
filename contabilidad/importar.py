"""Carga masiva de datos para migración y arranque.

Cada función acepta una lista de diccionarios (una fila = un dict) y devuelve
``{'importados': n, 'errores': [{'fila': i, 'error': '...'}]}``. Para leer un
archivo, usar `leer_csv` o `leer_xlsx` primero.

Plantillas disponibles en `PLANTILLAS` (encabezados + fila de ejemplo).
"""
from __future__ import annotations

import csv
import re
import io
import sqlite3

from . import asientos, cuentas, terceros
from .asientos import Linea
from .db import auditar


class ErrorImportacion(Exception):
    pass


# --------------------------------------------------------------- lectura
def leer_csv(contenido: bytes | str, *, delimiter: str | None = None) -> list[dict]:
    texto = contenido.decode("utf-8-sig") if isinstance(contenido, bytes) else contenido
    if delimiter is None:
        cab = texto.splitlines()[0] if texto else ""
        delimiter = ";" if cab.count(";") >= cab.count(",") else ","
    filas = list(csv.DictReader(io.StringIO(texto), delimiter=delimiter))
    return [{(k or "").strip().lower(): (v.strip() if isinstance(v, str) else v)
             for k, v in f.items()} for f in filas]


def leer_xlsx(contenido: bytes) -> list[dict]:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    ws = wb.active
    filas = list(ws.iter_rows(values_only=True))
    if not filas:
        return []
    cab = [str(c).strip().lower() if c is not None else "" for c in filas[0]]
    out = []
    for fila in filas[1:]:
        if all(c is None or c == "" for c in fila):
            continue
        out.append({cab[i]: fila[i] for i in range(len(cab)) if cab[i]})
    return out


def _num(v) -> float:
    if v in (None, ""):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        # "110.000" en Paraguay es ciento diez mil (punto de miles), no 110
        s = s.replace(".", "")
    return float(s or 0)


def _tasa(v) -> float:
    """IVA de la planilla: acepta 0.10 / 10 / "10%" (y lo mismo con 5)."""
    if v in (None, ""):
        return 0.10
    t = _num(str(v).replace("%", "") if isinstance(v, str) else v)
    return round(t / 100, 4) if t > 1 else t


# --------------------------------------------------------------- plan de cuentas
def importar_plan_cuentas(con: sqlite3.Connection, filas: list[dict],
                          usuario: str = "sistema") -> dict:
    ok, errs = 0, []
    # ordenar: los padres antes que los hijos (por longitud de código)
    for i, f in enumerate(sorted(filas, key=lambda x: len(str(x.get("codigo", "")))), 1):
        try:
            cod = str(f["codigo"]).strip()
            if cuentas.obtener(con, cod) is not None:
                continue
            padre = str(f.get("codigo_padre") or "").strip() or None
            cuentas.crear(con, cod, str(f["nombre"]).strip(),
                          str(f["naturaleza"]).strip().upper(), padre, usuario=usuario)
            ok += 1
        except Exception as e:  # noqa: BLE001
            errs.append({"fila": i, "error": str(e)})
    return {"importados": ok, "errores": errs}


# --------------------------------------------------------------- terceros
def importar_terceros(con: sqlite3.Connection, filas: list[dict],
                      usuario: str = "sistema") -> dict:
    ok, errs = 0, []
    for i, f in enumerate(filas, 1):
        try:
            tipo = str(f["tipo"]).strip().upper()
            nombre = str(f["nombre"]).strip()
            nif = str(f.get("ruc") or f.get("nif") or "").strip() or None
            if nif and con.execute("SELECT 1 FROM tercero WHERE tipo=? AND nif=?",
                                   (tipo, nif)).fetchone():
                continue
            terceros.crear(con, tipo, nombre, nif=nif,
                           email=str(f.get("email") or "").strip() or None,
                           dias_pago=int(_num(f.get("dias_pago") or 30)) or 30,
                           usuario=usuario)
            ok += 1
        except Exception as e:  # noqa: BLE001
            errs.append({"fila": i, "error": str(e)})
    return {"importados": ok, "errores": errs}


# --------------------------------------------------------------- saldos iniciales
def importar_saldos_iniciales(con: sqlite3.Connection, fecha: str, filas: list[dict],
                              *, cuenta_ajuste: str = "1200",
                              usuario: str = "sistema") -> dict:
    """Registra el asiento de apertura con los saldos de cada cuenta.

    Cada fila: {cuenta, debe, haber} (o {cuenta, saldo} con signo).
    Si no cuadra, la diferencia va a `cuenta_ajuste` (resultados acumulados).
    """
    if con.execute("SELECT 1 FROM asiento WHERE referencia = 'APERTURA'").fetchone():
        raise ErrorImportacion("Ya existe un asiento de apertura")
    lineas: list[Linea] = []
    errs = []
    td = th = 0.0
    for i, f in enumerate(filas, 1):
        try:
            cod = str(f["cuenta"]).strip()
            if "saldo" in f and "debe" not in f:
                s = _num(f["saldo"])
                debe, haber = (s, 0.0) if s >= 0 else (0.0, -s)
            else:
                debe, haber = _num(f.get("debe")), _num(f.get("haber"))
            if debe == 0 and haber == 0:
                continue
            lineas.append(Linea(cod, debe=round(debe, 2), haber=round(haber, 2),
                                detalle="Saldo inicial"))
            td += debe
            th += haber
        except Exception as e:  # noqa: BLE001
            errs.append({"fila": i, "error": str(e)})
    if errs:
        return {"importados": 0, "errores": errs}
    if not lineas:
        raise ErrorImportacion("No hay saldos que registrar")
    dif = round(td - th, 2)
    if abs(dif) > 0.005:
        if dif > 0:
            lineas.append(Linea(cuenta_ajuste, haber=dif, detalle="Ajuste de apertura"))
        else:
            lineas.append(Linea(cuenta_ajuste, debe=-dif, detalle="Ajuste de apertura"))
    aid = asientos.registrar(con, fecha, "Saldos iniciales / apertura", lineas,
                             referencia="APERTURA", usuario=usuario)
    auditar(con, "importar", "asiento", aid, "apertura", usuario)
    con.commit()
    return {"importados": 1, "asiento_id": aid, "diferencia_ajuste": dif, "errores": []}


# --------------------------------------------------------------- asientos
def importar_asientos(con: sqlite3.Connection, filas: list[dict],
                      usuario: str = "sistema") -> dict:
    """Cada fila es una línea; se agrupan por 'grupo'. Columnas:
    grupo, fecha, concepto, cuenta, debe, haber, [detalle], [centro]."""
    grupos: dict = {}
    for idx, f in enumerate(filas, 1):
        g = str(f.get("grupo") or f.get("asiento") or "").strip()
        if not g:
            # sin agrupador: esta fila es SU PROPIO asiento, no se fusiona con
            # las demás filas en blanco -- si no, filas de asientos distintos
            # con esa columna vacía terminaban mezcladas en un solo asiento
            # fabricado que no cuadra o mezcla conceptos ajenos.
            g = f"(sin grupo, fila {idx})"
        grupos.setdefault(g, []).append(f)
    ok, errs = 0, []
    for g, ls in grupos.items():
        try:
            cab = ls[0]
            lineas = [Linea(str(x["cuenta"]).strip(), debe=_num(x.get("debe")),
                            haber=_num(x.get("haber")),
                            detalle=str(x.get("detalle") or "").strip() or None,
                            centro=str(x.get("centro") or "").strip() or None) for x in ls]
            asientos.registrar(con, str(cab["fecha"]).strip(),
                               str(cab["concepto"]).strip(), lineas,
                               referencia=str(cab.get("referencia") or "").strip() or None,
                               usuario=usuario)
            ok += 1
        except Exception as e:  # noqa: BLE001
            errs.append({"grupo": g, "error": str(e)})
    return {"importados": ok, "errores": errs}


# --------------------------------------------------------------- facturas
def importar_facturas(con: sqlite3.Connection, filas: list[dict],
                      usuario: str = "sistema") -> dict:
    """Cada fila es un ítem; se agrupan por 'numero'. Columnas:
    tipo, ruc, tercero, numero, timbrado, fecha, condicion, descripcion,
    cantidad, precio_unitario, iva."""
    from . import facturas as fac
    grupos: dict = {}
    ok, errs = 0, []
    for idx, f in enumerate(filas, 1):
        numero = str(f.get("numero") or "").strip()
        if not numero:
            # sin número: no se puede fabricar uno (quedaría un número de
            # comprobante falso en la factura real) ni fusionar la fila con
            # otras filas también en blanco -- si no, ítems (y hasta
            # terceros) de facturas distintas se mezclaban en una sola
            # factura fabricada. Se reporta como error individual.
            errs.append({"fila": idx, "error": "La fila no tiene número de comprobante"})
            continue
        grupos.setdefault(numero, []).append(f)
    for numero, ls in grupos.items():
        try:
            cab = ls[0]
            tipo = str(cab["tipo"]).strip().upper()
            nif = str(cab.get("ruc") or cab.get("nif") or "").strip() or None
            nombre = str(cab.get("tercero") or "").strip()
            esperado = "CLIENTE" if tipo == "VENTA" else "PROVEEDOR"
            row = None
            if nif:
                row = con.execute("SELECT id FROM tercero WHERE tipo=? AND nif=?",
                                  (esperado, nif)).fetchone()
            if row is None and nombre:
                row = con.execute("SELECT id FROM tercero WHERE tipo=? AND nombre=?",
                                  (esperado, nombre)).fetchone()
            # el tercero creado para esta fila y la factura van en la MISMA
            # transacción: si registrar() falla después, no puede quedar un
            # tercero huérfano ya comiteado mientras la fila se reporta como
            # error (mismo patrón de atomicidad ya corregido en otros módulos).
            tercero_id = row["id"] if row else terceros.crear(
                con, esperado, nombre or "(sin nombre)", nif=nif, usuario=usuario, commit=False)
            items = [fac.Item(str(x.get("descripcion") or "Ítem").strip(),
                              _num(x["precio_unitario"]),
                              cantidad=_num(x.get("cantidad") or 1) or 1,
                              iva_tasa=_tasa(x.get("iva")))
                     for x in ls]
            fac.registrar(con, tipo, tercero_id, numero, str(cab["fecha"]).strip(), items,
                          timbrado=str(cab.get("timbrado") or "").strip() or None,
                          condicion=str(cab.get("condicion") or "CONTADO").strip().upper(),
                          cuenta=str(cab.get("cuenta") or "").strip() or None,
                          origen="INTEGRACION", usuario=usuario)
            ok += 1
        except Exception as e:  # noqa: BLE001
            con.rollback()
            errs.append({"numero": numero, "error": str(e)})
    return {"importados": ok, "errores": errs}


# --------------------------------------------------------------- despacho
IMPORTADORES = {
    "plan-cuentas": (importar_plan_cuentas, "codigo;nombre;naturaleza;codigo_padre"),
    "terceros": (importar_terceros, "tipo;nombre;ruc;email;dias_pago"),
    "asientos": (importar_asientos, "grupo;fecha;concepto;cuenta;debe;haber;detalle;centro"),
    "facturas": (importar_facturas,
                 "tipo;ruc;tercero;numero;timbrado;fecha;condicion;descripcion;cantidad;precio_unitario;iva"),
}

PLANTILLAS = {
    "plan-cuentas": [
        "codigo;nombre;naturaleza;codigo_padre",
        "1010;Caja chica;ACTIVO;57",
        "6285;Publicidad;GASTO;62",
    ],
    "terceros": [
        "tipo;nombre;ruc;email;dias_pago",
        "CLIENTE;Comercial Aurora SA;80012345-6;ventas@aurora.com.py;30",
        "PROVEEDOR;Servicios del Sur SRL;80055555-1;;60",
    ],
    "saldos-iniciales": [
        "cuenta;debe;haber",
        "5720;25000000;0",
        "4300;8000000;0",
        "4000;0;12000000",
        "1000;0;21000000",
    ],
    "asientos": [
        "grupo;fecha;concepto;cuenta;debe;haber;detalle;centro",
        "1;2026-02-01;Pago de servicios;6280;450000;0;Internet;ADMIN",
        "1;2026-02-01;Pago de servicios;5720;0;450000;;",
    ],
    "facturas": [
        "tipo;ruc;tercero;numero;timbrado;fecha;condicion;descripcion;cantidad;precio_unitario;iva",
        "COMPRA;80055555-1;Servicios del Sur SRL;001-001-0000123;12345678;2026-02-05;CREDITO;Mantenimiento;1;1650000;0.10",
        "VENTA;80012345-6;Comercial Aurora SA;001-001-0000045;87654321;2026-02-06;CONTADO;Mercadería;10;110000;0.10",
    ],
}
