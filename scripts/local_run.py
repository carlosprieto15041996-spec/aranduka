"""Arranca Aranduka en una PC local: SQLite, sin Docker. Lo usa `arrancar.bat`.

- Crea la base y el plan de cuentas si no existen (idempotente).
- Escribe su PID en `data/.servidor.pid` para que `apagar.bat` lo pueda cerrar.
- Por defecto escucha solo en 127.0.0.1 (esta PC). Para que entren otras PCs del
  estudio: `set ARANDUKA_HOST=0.0.0.0` antes de arrancar y activá el login
  (`aranduka` CLI o la pantalla de Usuarios).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PID = RAIZ / "data" / ".servidor.pid"


def _cargar_env() -> None:
    """Lee un `.env` de la carpeta del proyecto (si existe). Formato: CLAVE=valor
    por línea, `#` para comentarios. Una variable de entorno real tiene prioridad."""
    f = RAIZ / ".env"
    if not f.exists():
        return
    # utf-8-sig: tolera el BOM que agregan el Bloc de notas y PowerShell.
    for linea in f.read_text(encoding="utf-8-sig").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            k, _, v = linea.partition("=")
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> int:
    _cargar_env()
    host = os.environ.get("ARANDUKA_HOST", "127.0.0.1")
    port = int(os.environ.get("ARANDUKA_PORT", "8000"))

    from scripts.init_db import main as init_db
    init_db()

    PID.parent.mkdir(parents=True, exist_ok=True)
    PID.write_text(str(os.getpid()), encoding="utf-8")
    try:
        import uvicorn
        uvicorn.run("api.main:app", host=host, port=port, log_level="warning")
    finally:
        PID.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
