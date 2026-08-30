"""Copia de seguridad para ejecutar de forma programada (cron / Programador de tareas).

Crea una copia comprimida y conserva solo las `RETENCION` más recientes.

Windows (Programador de tareas), diario a las 23:00:
    Programa:   pythonw
    Argumentos: -m scripts.backup_programado
    Iniciar en: C:\\ruta\\a\\proyecto contable

Linux/Mac (crontab -e):
    0 23 * * *  cd "/ruta/proyecto contable" && python -m scripts.backup_programado
"""
from __future__ import annotations

import sys

from contabilidad import backups

RETENCION = 30


def main() -> int:
    try:
        r = backups.crear_backup(etiqueta="auto")
    except backups.ErrorBackup as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"Copia creada: {r['archivo']} ({r['bytes']:,} B)")

    copias = [b for b in backups.listar_backups() if "-auto" in b["archivo"]]
    for viejo in copias[RETENCION:]:
        (backups.dir_backups() / viejo["archivo"]).unlink(missing_ok=True)
        print(f"Eliminada copia antigua: {viejo['archivo']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
