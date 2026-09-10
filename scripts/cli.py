"""Punto de entrada de línea de comandos (`contable ...`).

    contable init [anio]        crea la base de datos y el plan de cuentas
    contable demo               carga datos de ejemplo
    contable serve [--port N]   levanta la API + interfaz web
    contable backup [etiqueta]  crea una copia de seguridad
    contable estudio migrar-iva  pasa el checklist de IVA viejo al calendario de vencimientos
    contable <reporte> ...      cualquier subcomando de scripts.reportes
"""
from __future__ import annotations

import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]

    if cmd == "init":
        from scripts.init_db import main as init_main
        init_main(int(rest[0]) if rest else None)
        return 0
    if cmd == "demo":
        from scripts.demo import main as demo_main
        demo_main()
        return 0
    if cmd == "serve":
        port = 8000
        if "--port" in rest:
            port = int(rest[rest.index("--port") + 1])
        import uvicorn
        uvicorn.run("api.main:app", host="0.0.0.0", port=port)
        return 0
    if cmd == "backup":
        from contabilidad import backups
        r = backups.crear_backup(etiqueta=rest[0] if rest else None)
        print(f"Copia creada: {r['archivo']} ({r['bytes']:,} B)")
        return 0
    if cmd == "estudio" and rest[:1] == ["migrar-iva"]:
        from contabilidad import conectar, inicializar, vencimientos
        con = conectar()
        inicializar(con)
        n = vencimientos.migrar_tarea_mes_iva(con)
        con.close()
        print(f"{n} presentación(es) de IVA migradas del checklist al calendario.")
        return 0

    from scripts.reportes import main as reportes_main
    return reportes_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
