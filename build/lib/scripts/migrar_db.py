"""Copia todos los datos de una base PostgreSQL a otra (p. ej. Render -> Neon).

    python -m scripts.migrar_db --desde "postgresql://origen..." --hacia "postgresql://destino..."

- Crea el esquema en el destino (idempotente) y copia todas las filas, tabla por tabla.
- No borra ni modifica nada en el origen.
- Durante la carga quita las claves foráneas del destino y las vuelve a poner al final,
  así el orden de las tablas no importa (incluye tablas con auto-referencia).
- Reajusta los contadores de id (secuencias).
- Al final compara la cantidad de filas de cada tabla.

Requiere `psycopg` (`pip install "psycopg[binary]"`).

Alternativa sin scripts: casi todos los servicios (Neon incluido) tienen un
asistente "importar desde otra base PostgreSQL" al que solo se le pega la URL del
origen. Ver docs/neon.md.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def _tablas(cur) -> list[str]:
    cur.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name")
    return [r[0] for r in cur.fetchall()]


def _fks_del_esquema() -> list[str]:
    """Sentencias `ALTER TABLE ... ADD FOREIGN KEY ...` que genera la traducción a PostgreSQL."""
    from contabilidad.db import ESQUEMA, _a_postgres
    pg = _a_postgres(ESQUEMA.read_text(encoding="utf-8"))
    return [ln.strip().rstrip(";") for ln in pg.splitlines()
            if ln.strip().upper().startswith("ALTER TABLE") and "ADD FOREIGN KEY" in ln.upper()]


def _quitar_fks(cur) -> None:
    cur.execute("SELECT conrelid::regclass::text, conname FROM pg_constraint WHERE contype = 'f'")
    for tabla, nombre in cur.fetchall():
        cur.execute(f'ALTER TABLE {tabla} DROP CONSTRAINT IF EXISTS "{nombre}"')


def _reponer_fks(cur) -> None:
    for stmt in _fks_del_esquema():
        try:
            cur.execute(stmt)
        except Exception as e:                       # ya existe / nombre distinto
            if "already exists" not in str(e):
                print(f"  aviso: {stmt} -> {e}", file=sys.stderr)


def _resetear_secuencias(cur, tablas: list[str]) -> None:
    for t in tablas:
        cur.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='public' "
            "AND table_name=%s AND column_default LIKE 'nextval(%%'", (t,))
        for (col,) in cur.fetchall():
            cur.execute("SELECT pg_get_serial_sequence(%s, %s)", (t, col))
            seq = cur.fetchone()[0]
            if seq:
                cur.execute(f'SELECT setval(%s, COALESCE((SELECT MAX("{col}") FROM "{t}"), 1))', (seq,))


def main(argv: list[str] | None = None) -> int:
    import psycopg

    p = argparse.ArgumentParser(description="Migra los datos entre dos bases PostgreSQL.")
    p.add_argument("--desde", default=os.environ.get("DATABASE_URL"),
                   help="URL de la base ORIGEN (por defecto, la variable DATABASE_URL)")
    p.add_argument("--hacia", required=True, help="URL de la base DESTINO")
    a = p.parse_args(argv)
    if not a.desde:
        print("Falta --desde (o la variable DATABASE_URL).", file=sys.stderr)
        return 2
    if a.desde == a.hacia:
        print("El origen y el destino son iguales.", file=sys.stderr)
        return 2

    print("1/4  Creando el esquema en el destino…")
    os.environ["DATABASE_URL"] = a.hacia
    from contabilidad import conectar, inicializar
    d0 = conectar(); inicializar(d0); d0.close()

    orig = psycopg.connect(a.desde, autocommit=False)
    dest = psycopg.connect(a.hacia, autocommit=False)
    oc, dc = orig.cursor(), dest.cursor()
    try:
        tablas = _tablas(oc)
        print(f"2/4  Vaciando el destino y quitando claves foráneas ({len(tablas)} tablas)…")
        _quitar_fks(dc)
        dc.execute("TRUNCATE " + ", ".join(f'"{t}"' for t in tablas) + " RESTART IDENTITY CASCADE")

        print("3/4  Copiando datos…")
        resumen = {}
        for t in tablas:
            oc.execute(f'SELECT * FROM "{t}"')
            filas = oc.fetchall()
            cols = [c.name for c in oc.description]
            if filas:
                col_list = ", ".join(f'"{c}"' for c in cols)
                marc = ", ".join(["%s"] * len(cols))
                dc.executemany(f'INSERT INTO "{t}" ({col_list}) VALUES ({marc})',
                               [tuple(f) for f in filas])
            dc.execute(f'SELECT COUNT(*) FROM "{t}"')
            escritas = dc.fetchone()[0]
            resumen[t] = (len(filas), escritas)
            print(f"     {t:28} {len(filas):>7} -> {escritas:>7}"
                  f"  {'OK' if len(filas) == escritas else 'DIFERENCIA'}")

        print("4/4  Reponiendo claves foráneas y contadores…")
        _reponer_fks(dc)
        _resetear_secuencias(dc, tablas)
        dest.commit()
    except Exception:
        dest.rollback()
        raise
    finally:
        orig.close()
        dest.close()

    dif = [t for t, (x, y) in resumen.items() if x != y]
    print("\n" + ("✔ Migración completa. Todas las tablas coinciden."
                  if not dif else f"⚠ Diferencias en: {', '.join(dif)}"))
    print("Ahora poné DATABASE_URL apuntando a la base nueva y probá el login.")
    return 0 if not dif else 1


if __name__ == "__main__":
    raise SystemExit(main())
