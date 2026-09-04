"""Tests de propiedad: en vez de "esta función hace lo que espero", cargan
cientos de operaciones variadas y verifican que las invariantes contables NUNCA
se rompen, pase lo que pase (incluidas las operaciones que fallan a propósito
por una regla de negocio). Fuzzing determinista (semilla fija) — sin dependencias
nuevas.
"""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import terceros, facturas, notas, cartera, reportes, seguridad
from contabilidad.facturas import Item, ErrorFactura
from contabilidad.notas import ErrorNota
from contabilidad.cartera import ErrorCartera
from contabilidad.asientos import ErrorAsiento

_ERRORES_ESPERABLES = (ErrorFactura, ErrorNota, ErrorCartera, ErrorAsiento)


def _fecha(rng, anio=2026):
    return f"{anio}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"


def _verificar_invariantes(con, contexto):
    bc = reportes.balance_comprobacion(con)
    assert bc["cuadra"], f"el balance de comprobación no cuadra tras {contexto}: {bc}"
    au = seguridad.verificar_auditoria(con)
    assert au["integra"], f"la cadena de auditoría se rompió tras {contexto}: {au}"


@pytest.mark.parametrize("semilla", [20260904, 7, 12345])
def test_propiedad_el_libro_siempre_cuadra(con, semilla):
    """Cientos de facturas/notas/cobros/anulaciones/ediciones al azar. Después de
    CADA operación (haya tenido éxito o rebotado por una regla de negocio), el
    balance de comprobación tiene que cuadrar y la auditoría tiene que verificar.
    Repetido con 3 semillas distintas para no depender de una sola secuencia."""
    rng = random.Random(semilla)
    cli = terceros.crear(con, "CLIENTE", f"Cliente fuzz {semilla}")
    prov = terceros.crear(con, "PROVEEDOR", f"Proveedor fuzz {semilla}")
    vivas: list[int] = []          # ids de factura que todavía se pueden tocar
    n = 250
    exitos = 0

    for i in range(n):
        op = rng.choice(["factura", "nota", "anular", "editar", "aplicar", "reimputar"])
        try:
            if op == "factura":
                tipo = rng.choice(["COMPRA", "VENTA"])
                tercero = prov if tipo == "COMPRA" else cli
                cant = rng.randint(1, 6)
                precio = rng.randint(1_000, 900_000)
                iva = rng.choice([0.10, 0.05, 0.0])
                cond = rng.choice(["CONTADO", "CREDITO"])
                fid = facturas.registrar(
                    con, tipo, tercero, f"F-{semilla}-{i}", _fecha(rng),
                    [Item(f"ítem {i}", precio, cant, iva)], condicion=cond)
                vivas.append(fid)

            elif op == "nota" and vivas:
                fid = rng.choice(vivas)
                f = facturas.obtener(con, fid)
                notas.registrar(
                    con, rng.choice(["NC", "ND"]), f["tipo"], f["tercero_id"],
                    f"N-{semilla}-{i}", _fecha(rng),
                    [Item("ajuste", rng.randint(500, 200_000), 1, rng.choice([0.10, 0.05, 0.0]))],
                    factura_id=fid, motivo=rng.choice(["DEVOLUCION", "AJUSTE", "DESCUENTO"]))

            elif op == "anular" and vivas:
                fid = rng.choice(vivas)
                facturas.anular(con, fid, _fecha(rng))

            elif op == "editar" and vivas:
                fid = rng.choice(vivas)
                f = facturas.obtener(con, fid)
                facturas.editar(
                    con, fid, tercero_id=f["tercero_id"], numero=f["numero"], fecha=_fecha(rng),
                    items=[Item("editado", rng.randint(1_000, 500_000), rng.randint(1, 4),
                                rng.choice([0.10, 0.05, 0.0]))],
                    condicion=f["condicion"])

            elif op == "aplicar" and vivas:
                fid = rng.choice(vivas)
                f = facturas.obtener(con, fid)
                if f["pendiente"] and f["pendiente"] > 0:
                    cartera.aplicar(con, f["documento_id"],
                                    round(f["pendiente"] * rng.uniform(0.1, 1.0), 2),
                                    _fecha(rng), medio=rng.choice(["caja", "banco"]))

            elif op == "reimputar" and vivas:
                fid = rng.choice(vivas)
                f = facturas.obtener(con, fid)
                cuenta = "6280" if f["tipo"] == "COMPRA" else "7050"
                facturas.reimputar(con, fid, cuenta)

            exitos += 1
        except _ERRORES_ESPERABLES:
            pass   # regla de negocio (factura anulada, sin pendiente, etc.) — esperado
        _verificar_invariantes(con, f"operación #{i} ({op})")

    assert exitos > n * 0.3, f"muy pocas operaciones exitosas ({exitos}/{n}); revisar el fuzzer"
