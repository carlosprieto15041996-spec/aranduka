"""Crea la base de datos, el ejercicio en curso y carga el plan de cuentas base."""
from __future__ import annotations

from datetime import date

from contabilidad import conectar, inicializar, cuentas
from contabilidad.asientos import asegurar_ejercicio
from contabilidad.plan_base import PLAN_BASE


def main(anio: int | None = None) -> None:
    anio = anio or date.today().year
    con = conectar()
    inicializar(con)
    asegurar_ejercicio(con, anio)
    n = cuentas.cargar_plan(con, PLAN_BASE)
    print(f"Base de datos lista. Ejercicio {anio} abierto. {n} cuentas nuevas cargadas.")
    con.close()


if __name__ == "__main__":
    import sys
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
