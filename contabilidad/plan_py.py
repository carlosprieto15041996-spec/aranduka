"""Numeración paraguaya del plan de cuentas (Manual Maestro v3, D1).

Internamente Aranduka usa códigos de tipo PGC (57 caja, 40 proveedores, 70
ventas…), y esos códigos están en todo el sistema (asientos automáticos,
retenciones, Marangatú). Cambiarlos rompería la contabilidad ya cargada, así
que en vez de migrar se calcula una **equivalencia** a la estructura decimal
que usan los estudios en Paraguay y la que esperan los auditores y los anexos
de la DNIT:

    1 Activo        1.1 corriente        1.2 no corriente
    2 Pasivo        2.1 corriente        2.2 no corriente
    3 Patrimonio    3.1 patrimonio neto
    4 Ingresos      4.1 operativos       4.2 otros ingresos
    5 Egresos       5.1 costo de ventas  5.2 gastos operativos   5.3 otros egresos

Cada cuenta imputable recibe `<subgrupo>.<nn>` en el orden de su código
interno. Si el contador quiere un número fijo, lo carga en `cuenta.codigo_py`
y ese valor manda. Los informes para la DNIT (EEFF Form. 158) y el plan de
cuentas exportado muestran este código.
"""
from __future__ import annotations

import sqlite3

SUBGRUPOS = {
    "1.1": "Activo corriente", "1.2": "Activo no corriente",
    "2.1": "Pasivo corriente", "2.2": "Pasivo no corriente",
    "3.1": "Patrimonio neto",
    "4.1": "Ingresos operativos", "4.2": "Otros ingresos",
    "5.1": "Costo de ventas", "5.2": "Gastos operativos", "5.3": "Otros egresos",
}


def subgrupo(codigo: str, naturaleza: str) -> str:
    """Subgrupo paraguayo de una cuenta interna."""
    c, n = str(codigo), (naturaleza or "").upper()
    if n == "ACTIVO":
        return "1.2" if c.startswith("2") else "1.1"
    if n == "PASIVO":
        return "2.2" if c.startswith("55") else "2.1"
    if n == "PATRIMONIO":
        return "3.1"
    if n == "INGRESO":
        return "4.1" if c.startswith("70") else "4.2"
    if c[:2] in ("60", "61"):
        return "5.1"
    if c[:2] in ("62", "64", "68"):
        return "5.2"
    return "5.3"


def equivalencias(con: sqlite3.Connection) -> dict[str, str]:
    """{código interno: código paraguayo} de todas las cuentas."""
    sql = "SELECT codigo, naturaleza, imputable, codigo_py FROM cuenta ORDER BY codigo"
    out: dict[str, str] = {}
    contador: dict[str, int] = {}
    for r in con.execute(sql).fetchall():
        sub = subgrupo(r["codigo"], r["naturaleza"])
        fijo = (r["codigo_py"] or "").strip()
        if fijo:
            out[r["codigo"]] = fijo
        elif r["imputable"]:
            contador[sub] = contador.get(sub, 0) + 1
            out[r["codigo"]] = f"{sub}.{contador[sub]:02d}"
        else:
            out[r["codigo"]] = sub
    return out

