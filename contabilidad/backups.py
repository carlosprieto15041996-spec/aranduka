"""Copias de seguridad de la base de datos.

- SQLite: copia en caliente con la API `backup` + verificación de integridad.
- PostgreSQL: volcado con `pg_dump` (requiere el cliente de PostgreSQL en el PATH).
  Los servicios gestionados (Neon, Supabase, Railway) además hacen copias solos.
"""
from __future__ import annotations

import re

import gzip
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

from .db import auditar, conectar, ruta_db, url_postgres


def dir_backups() -> Path:
    """Carpeta de copias, junto a la base de datos en uso."""
    return ruta_db().parent / "backups"


class ErrorBackup(Exception):
    pass


def _integridad(ruta: Path) -> bool:
    """Verifica una copia. Detecta por contenido si es una base SQLite o un volcado
    de PostgreSQL (pg_dump), comprimido o no."""
    p = Path(ruta)
    try:
        if p.suffix == ".gz":
            with gzip.open(p, "rb") as fh:
                cab = fh.read(64)
        else:
            cab = p.read_bytes()[:64]
    except OSError:
        return False
    if not cab:
        return False
    if cab.startswith(b"SQLite format 3\x00"):
        origen = p
        if p.suffix == ".gz":                       # descomprimir para el PRAGMA
            origen = p.with_suffix(".sqlite.chk")
            _descomprimir(p, origen)
        con = sqlite3.connect(origen)
        try:
            return con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        except sqlite3.DatabaseError:
            return False
        finally:
            con.close()
            if origen != p:
                origen.unlink(missing_ok=True)
    # no es SQLite → volcado de PostgreSQL: basta con que abra y tenga contenido
    return True


def _resolver(archivo: str | Path) -> Path:
    p = Path(archivo)
    return p if p.is_absolute() else dir_backups() / p


def _pg_backup(carpeta: Path, nombre: str) -> Path:
    if not shutil.which("pg_dump"):
        raise ErrorBackup(
            "PostgreSQL: falta 'pg_dump' en el PATH. Instalá el cliente de PostgreSQL "
            "(postgresql-client) o usá las copias automáticas de tu proveedor (Neon, Supabase…).")
    final = carpeta / f"{nombre}.sql.gz"
    proc = subprocess.run(
        ["pg_dump", "--no-owner", "--no-privileges", "--clean", "--if-exists", url_postgres()],
        capture_output=True)
    if proc.returncode != 0:
        raise ErrorBackup(f"pg_dump falló: {proc.stderr.decode(errors='replace')[:300]}")
    with gzip.open(final, "wb") as f:
        f.write(proc.stdout)
    return final


def crear_backup(destino: str | Path | None = None, *, comprimir: bool = True,
                 etiqueta: str | None = None) -> dict:
    """Copia consistente de la base de datos en uso."""
    sello = datetime.now().strftime("%Y%m%d-%H%M%S")
    # la etiqueta va en el nombre del archivo: sin esto, "../../x" escribía
    # fuera de la carpeta de backups
    etiqueta = re.sub(r"[^A-Za-z0-9_-]", "", etiqueta or "")[:40]
    nombre = f"aranduka-{sello}" + (f"-{etiqueta}" if etiqueta else "")

    if url_postgres():
        carpeta = dir_backups()
        carpeta.mkdir(parents=True, exist_ok=True)
        final = _pg_backup(carpeta, nombre)
        if not _integridad(final):
            final.unlink(missing_ok=True)
            raise ErrorBackup("El volcado de PostgreSQL no pasó la verificación de integridad")
        con = conectar()
        try:
            auditar(con, "backup", "base_datos", None, final.name)
            con.commit()
        finally:
            con.close()
        return {"archivo": str(final), "bytes": final.stat().st_size,
                "comprimido": True, "sello": sello, "motor": "postgresql"}

    origen = ruta_db()
    if not origen.exists():
        raise ErrorBackup(f"La base de datos {origen} no existe")
    carpeta = dir_backups()
    carpeta.mkdir(parents=True, exist_ok=True)
    tmp = carpeta / f"{nombre}.db"

    src = sqlite3.connect(origen)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    if not _integridad(tmp):
        tmp.unlink(missing_ok=True)
        raise ErrorBackup("La copia no pasó la verificación de integridad")

    final = Path(destino) if destino else tmp
    if comprimir and destino is None:
        final = carpeta / f"{nombre}.db.gz"
        with open(tmp, "rb") as f_in, gzip.open(final, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
        tmp.unlink()
    elif destino:
        shutil.move(str(tmp), final)

    con = conectar(origen)
    try:
        auditar(con, "backup", "base_datos", None, final.name)
        con.commit()
    finally:
        con.close()
    return {"archivo": str(final), "bytes": final.stat().st_size,
            "comprimido": final.suffix == ".gz", "sello": sello}


def listar_backups() -> list[dict]:
    carpeta = dir_backups()
    if not carpeta.is_dir():
        return []
    filas = []
    copias = list(carpeta.glob("aranduka-*")) + list(carpeta.glob("contabilidad-*"))
    for p in sorted(copias, key=lambda x: x.name, reverse=True):
        st = p.stat()
        filas.append({"archivo": p.name, "bytes": st.st_size,
                      "modificado": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
    return filas


def _descomprimir(origen: Path, destino: Path) -> None:
    with gzip.open(origen, "rb") as f_in, open(destino, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)


def restaurar(archivo: str | Path, *, confirmar: bool = False) -> dict:
    """Restaura la base de datos desde una copia. Guarda antes la actual como -pre-restore."""
    if not confirmar:
        raise ErrorBackup("Pase confirmar=True: la restauración sobrescribe la base de datos actual")
    origen = _resolver(archivo)
    if not origen.exists():
        raise ErrorBackup(f"No existe la copia {origen}")

    if url_postgres():
        if not shutil.which("psql"):
            raise ErrorBackup("PostgreSQL: falta 'psql' en el PATH para restaurar.")
        datos = gzip.open(origen, "rb").read() if origen.suffix == ".gz" else origen.read_bytes()
        proc = subprocess.run(["psql", "--quiet", "--set", "ON_ERROR_STOP=1", url_postgres()],
                              input=datos, capture_output=True)
        if proc.returncode != 0:
            raise ErrorBackup(f"psql falló: {proc.stderr.decode(errors='replace')[:300]}")
        from .db import _INICIALIZADAS
        _INICIALIZADAS.clear()
        return {"restaurado_desde": origen.name, "respaldo_previo": None, "motor": "postgresql"}

    actual = ruta_db()
    tmp = actual.with_suffix(".restore.tmp")
    if origen.suffix == ".gz":
        _descomprimir(origen, tmp)
    else:
        shutil.copyfile(origen, tmp)
    if not _integridad(tmp):
        tmp.unlink(missing_ok=True)
        raise ErrorBackup("La copia está corrupta (falló integrity_check)")

    respaldo = None
    if actual.exists():
        respaldo = actual.with_name(actual.stem + "-pre-restore-" +
                                    datetime.now().strftime("%Y%m%d-%H%M%S") + ".db")
        shutil.copyfile(actual, respaldo)
        if not _integridad(respaldo):
            respaldo.unlink(missing_ok=True)
            tmp.unlink(missing_ok=True)
            raise ErrorBackup(
                "No se pudo verificar el respaldo de la base actual antes de restaurar; "
                "se abortó para no sobrescribirla sin una copia previa confiable")
    # tmp.replace(actual) en vez de shutil.move(): tmp vive junto a `actual`
    # (mismo directorio -> misma unidad/filesystem), así que el reemplazo es
    # un rename atómico. shutil.move() cae a copiar+borrar cuando cruza de
    # filesystem, y una interrupción a mitad de esa copia dejaría la base de
    # producción truncada; el rename atómico no tiene ese estado intermedio.
    tmp.replace(actual)
    return {"restaurado_desde": origen.name, "respaldo_previo": respaldo.name if respaldo else None}


def verificar(archivo: str | Path) -> bool:
    origen = _resolver(archivo)
    if origen.suffix == ".gz":
        tmp = origen.with_suffix(".chk")
        _descomprimir(origen, tmp)
        try:
            return _integridad(tmp)
        finally:
            tmp.unlink(missing_ok=True)
    return _integridad(origen)
