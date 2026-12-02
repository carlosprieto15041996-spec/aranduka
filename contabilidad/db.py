"""Conexión a la base de datos, esquema y auditoría (cadena de hash).

Soporta dos motores, **ambos gratuitos**:

* **SQLite** (por defecto) — un archivo, cero configuración. Ideal para una PC.
* **PostgreSQL** — para varias PC en red o acceso por internet. Se activa poniendo
  la variable de entorno ``DATABASE_URL`` (p. ej. ``postgresql://user:pass@host:5432/aranduka``).

El resto del código no cambia: sigue usando ``con.execute("... ?", params)``,
``cur.lastrowid`` y ``except sqlite3.IntegrityError``. La capa PostgreSQL traduce
el SQL y las excepciones al vuelo.
"""
from __future__ import annotations

import contextvars
import hashlib
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DB_POR_DEFECTO = RAIZ / "data" / "contabilidad.db"
ESQUEMA = Path(__file__).resolve().parent / "esquema.sql"

# Usuario efectivo de la operación en curso (lo fija la capa de seguridad de la API).
USUARIO_ACTUAL: contextvars.ContextVar[str] = contextvars.ContextVar("usuario_actual", default="sistema")
# Empresa (cliente del estudio contable) sobre la que opera el request; None = base única.
EMPRESA_ACTUAL: contextvars.ContextVar[str | None] = contextvars.ContextVar("empresa_actual", default=None)
# Rol del usuario efectivo ("" si no hay seguridad activa).
ROL_ACTUAL: contextvars.ContextVar[str] = contextvars.ContextVar("rol_actual", default="")


# ---------------------------------------------------------------- selección de motor
def url_postgres() -> str | None:
    url = os.environ.get("DATABASE_URL", "").strip()
    return url or None


def motor() -> str:
    return "postgresql" if url_postgres() else "sqlite"


def ruta_db() -> Path:
    return Path(os.environ.get("CONTABILIDAD_DB", DB_POR_DEFECTO))


# ---------------------------------------------------------------- tablas con id serial
def _tablas_con_id() -> set[str]:
    """Tablas cuya PK es `id ... AUTOINCREMENT` (para añadir RETURNING id en PostgreSQL)."""
    txt = ESQUEMA.read_text(encoding="utf-8")
    out: set[str] = set()
    for m in re.finditer(r"CREATE TABLE IF NOT EXISTS (\w+)\s*\(", txt):
        cuerpo = txt[m.end():].split("\n);", 1)[0]   # solo el cuerpo de ESTA tabla
        if re.search(r"\bid\b[^,\n]*INTEGER PRIMARY KEY AUTOINCREMENT", cuerpo, re.I):
            out.add(m.group(1).lower())
    return out


_TABLAS_ID = _tablas_con_id()

# datetime('now') de SQLite → texto ISO en UTC ('YYYY-MM-DD HH:MM:SS')
_PG_AHORA = "to_char((now() at time zone 'UTC'), 'YYYY-MM-DD HH24:MI:SS')"


def _traducir(sql: str, con_params: bool, quiere_id: bool = True) -> tuple[str, bool]:
    """Adapta una sentencia SQLite a PostgreSQL. Devuelve (sql, se_añadió_RETURNING_id)."""
    sql = re.sub(r"datetime\('now'\)", _PG_AHORA, sql, flags=re.I)
    # julianday(a) - julianday(b)  →  (a::date - b::date)   (diferencia en días)
    sql = re.sub(r"CAST\(\s*julianday\((.*?)\)\s*-\s*julianday\((.*?)\)\s*AS INTEGER\s*\)",
                 r"(\1)::date - (\2)::date", sql, flags=re.I)
    # ROUND(expr, n): PostgreSQL solo tiene round(numeric, int)
    sql = re.sub(r"\bROUND\s*\(\s*([^(),]+?)\s*,\s*(\d+)\s*\)", r"ROUND((\1)::numeric, \2)", sql, flags=re.I)
    # ("INSERT OR REPLACE" NO se traduce a propósito: sin la columna de
    #  conflicto no hay forma segura de armar el ON CONFLICT DO UPDATE. Nadie
    #  lo usa hoy — si alguien lo agrega, mejor que falle fuerte en PostgreSQL
    #  [sintaxis inválida] a que se cuele como un INSERT liso y silencioso.)
    or_ignore = re.search(r"INSERT\s+OR\s+IGNORE\s+INTO", sql, re.I) is not None
    sql = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", sql, flags=re.I)

    add_id = False
    mins = re.match(r"\s*INSERT\s+INTO\s+(\w+)", sql, re.I)
    if mins and quiere_id and mins.group(1).lower() in _TABLAS_ID and "RETURNING" not in sql.upper():
        add_id = True

    if con_params:
        # `%` literal (p. ej. LIKE '57%') debe escaparse antes de poner los marcadores
        sql = sql.replace("%", "%%").replace("?", "%s")

    if or_ignore and "ON CONFLICT" not in sql.upper():
        sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    if add_id:
        sql = sql.rstrip().rstrip(";") + " RETURNING id"
    return sql, add_id


def _split_sentencias(script: str) -> list[str]:
    # los comentarios `-- ...` pueden contener ';', así que se quitan antes de partir
    limpio = re.sub(r"--[^\n]*", "", script)
    return [s.strip() for s in limpio.split(";") if s.strip()]


def _a_postgres(esquema: str) -> str:
    """Convierte `esquema.sql` (SQLite) a PostgreSQL: FKs diferidas, BIGSERIAL, tipos."""
    lineas, fks, tabla = [], [], None
    for ln in esquema.split("\n"):
        mt = re.match(r"\s*CREATE TABLE IF NOT EXISTS (\w+)", ln)
        if mt:
            tabla = mt.group(1)
        mref = re.search(r"\s*REFERENCES\s+(\w+)\s*\(\s*(\w+)\s*\)", ln)
        if mref and tabla:
            mcol = re.match(r"\s*(\w+)\s", ln)
            if mcol:
                fks.append(f"ALTER TABLE {tabla} ADD FOREIGN KEY ({mcol.group(1)}) "
                           f"REFERENCES {mref.group(1)}({mref.group(2)});")
                ln = ln[:mref.start()].rstrip() + ln[mref.end():]
        lineas.append(ln)
    sql = "\n".join(lineas)
    sql = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", "BIGSERIAL PRIMARY KEY", sql, flags=re.I)
    sql = re.sub(r"\bAUTOINCREMENT\b", "", sql, flags=re.I)
    sql = re.sub(r"datetime\('now'\)", _PG_AHORA, sql, flags=re.I)
    sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql)
    sql = re.sub(r"\bBLOB\b", "BYTEA", sql)
    return sql + "\n\n-- claves foráneas (diferidas para permitir referencias adelantadas)\n" + "\n".join(fks)


# ---------------------------------------------------------------- envoltura PostgreSQL
class _CursorPG:
    def __init__(self, cur):
        self._c = cur
        self.lastrowid = None

    def __iter__(self):
        return iter(self._c)

    def fetchone(self):
        return self._c.fetchone()

    def fetchall(self):
        return self._c.fetchall()

    @property
    def rowcount(self):
        return self._c.rowcount


def _fila_factory(cur):
    cols = [d.name for d in cur.description] if cur.description else []

    def make(values):
        return _Fila(cols, values)
    return make


class _Fila(dict):
    """Fila accesible por nombre (r["x"]) y por posición (r[0]); `dict(r)` funciona."""
    __slots__ = ("_v",)

    def __init__(self, cols, values):
        super().__init__(zip(cols, values))
        object.__setattr__(self, "_v", tuple(values))

    def __getitem__(self, k):
        if isinstance(k, int):
            return self._v[k]
        return dict.__getitem__(self, k)


class ConexionPG:
    """Imita la parte de `sqlite3.Connection` que usa el proyecto, sobre psycopg 3."""
    tipo = "postgresql"

    def __init__(self, dsn: str, *, pooled: bool = False):
        import psycopg
        self._psycopg = psycopg
        self._dsn = dsn
        self._pooled = pooled          # si True, close() devuelve la conexión al pool
        self._usada = time.monotonic()
        self._con = psycopg.connect(dsn, autocommit=False, row_factory=_fila_factory)

    # `con.row_factory = ...` de db.py se ignora (ya lo fija psycopg)
    row_factory = None

    def _ejecutar(self, sql, params, *, many=False, quiere_id=True):
        cur = self._con.cursor()
        sql2, add_id = _traducir(sql, con_params=bool(params) or many,
                                 quiere_id=quiere_id and not many)
        try:
            if many:
                cur.executemany(sql2, [list(p) for p in params])
            elif params:
                cur.execute(sql2, list(params))
            else:
                cur.execute(sql2)
        except self._psycopg.errors.IntegrityError as e:
            self._con.rollback()
            raise sqlite3.IntegrityError(str(e).strip()) from e
        except self._psycopg.Error as e:
            self._con.rollback()
            raise sqlite3.OperationalError(str(e).strip()) from e
        env = _CursorPG(cur)
        if add_id:
            fila = cur.fetchone()
            env.lastrowid = fila[0] if fila else None
        return env

    def execute(self, sql, params=()):
        return self._ejecutar(sql, params)

    def executemany(self, sql, seq):
        return self._ejecutar(sql, list(seq), many=True)

    def executescript(self, script):
        for stmt in _split_sentencias(script):
            self._con.execute(stmt)
        return self

    def commit(self):
        self._con.commit()

    def rollback(self):
        self._con.rollback()

    def close(self):
        if self._pooled and _pool_devolver(self):
            return
        self._con.close()

    def _cerrar_real(self):
        try:
            self._con.close()
        except Exception:
            pass

    def _sano(self) -> bool:
        """La conexión sigue viva y utilizable."""
        if getattr(self._con, "closed", False):
            return False
        try:
            self._con.rollback()                       # descarta estado de la request previa
            if time.monotonic() - self._usada > 240:   # ociosa: Neon pudo cortarla
                self._con.execute("SELECT 1")
                self._con.rollback()
            return True
        except Exception:
            return False


# ---------------------------------------------------------------- pool PostgreSQL
# Reusar conexiones evita repetir el handshake TLS+auth (caro con una base remota
# como Neon). Pool chico por DSN; el resto se cierra de verdad.
_POOL: dict[str, list["ConexionPG"]] = {}
_POOL_LOCK = threading.Lock()
_POOL_MAX = int(os.environ.get("ARANDUKA_POOL_MAX", "8"))


def _pool_tomar(dsn: str) -> "ConexionPG | None":
    while True:
        with _POOL_LOCK:
            libres = _POOL.get(dsn)
            con = libres.pop() if libres else None
        if con is None:
            return None
        if con._sano():
            con._usada = time.monotonic()
            return con
        con._cerrar_real()          # estaba muerta: probar con la siguiente


def cerrar_pool(dsn: str | None = None) -> None:
    """Cierra de verdad las conexiones en reposo del pool (todas, o las de un DSN).

    Necesario antes de un `DROP DATABASE`: PostgreSQL lo rechaza mientras haya
    sesiones abiertas contra esa base, y el pool guarda conexiones ociosas.
    """
    with _POOL_LOCK:
        claves = [dsn] if dsn is not None else list(_POOL.keys())
        for k in claves:
            for con in _POOL.pop(k, []):
                try:
                    con._cerrar_real()
                except Exception:
                    pass
    if dsn is None:
        _INICIALIZADAS.clear()


def _pool_devolver(con: "ConexionPG") -> bool:
    if getattr(con._con, "closed", False):
        return False
    try:
        con._con.rollback()          # cierra cualquier transacción abierta
    except Exception:
        con._cerrar_real()
        return False
    with _POOL_LOCK:
        libres = _POOL.setdefault(con._dsn, [])
        if len(libres) >= _POOL_MAX:
            return False
        con._usada = time.monotonic()
        libres.append(con)
    return True


# ---------------------------------------------------------------- conexión
def _conectar_sqlite(destino: Path):
    destino.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(destino)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def conectar(ruta: str | os.PathLike | None = None):
    """Conexión a la base **base** (la que nombran DATABASE_URL / CONTABILIDAD_DB).

    En modo multiempresa esta base actúa de *control* (usuarios del estudio +
    directorio de empresas). Cada empresa usa `conectar_empresa(slug)`.
    """
    dsn = url_postgres()
    if dsn and ruta is None:
        return _pool_tomar(dsn) or ConexionPG(dsn, pooled=True)
    return _conectar_sqlite(Path(ruta) if ruta is not None else ruta_db())


# ---------------------------------------------------------------- multiempresa
_RE_SLUG = re.compile(r"[^a-z0-9_]+")


def slugificar(nombre: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", (nombre or "").strip().lower())
    s = s.encode("ascii", "ignore").decode()
    s = _RE_SLUG.sub("_", s).strip("_")
    return (s or "empresa")[:40]


def _nombre_db(dsn: str) -> str:
    m = re.search(r"/([^/?]+)(\?|$)", dsn)
    return m.group(1) if m else "aranduka"


def _dsn_con_db(dsn: str, nueva: str) -> str:
    return re.sub(r"/[^/?]+(\?|$)", f"/{nueva}\\1", dsn, count=1)


def dsn_empresa(slug: str) -> str | None:
    """DSN/ruta de la base de una empresa (None si es SQLite -> devuelve la ruta por `conectar_empresa`)."""
    dsn = url_postgres()
    if dsn:
        base = _nombre_db(dsn)
        return _dsn_con_db(dsn, f"{base}_e_{slug}")
    return None


def dir_empresas() -> Path:
    """Carpeta de las bases SQLite de empresa: al lado de la base de control
    (`CONTABILIDAD_DB`). Antes era siempre <repo>/data/empresas, así que dos
    instalaciones con distinta CONTABILIDAD_DB compartían las empresas."""
    if os.environ.get("CONTABILIDAD_DB"):
        return ruta_db().parent / "empresas"
    return RAIZ / "data" / "empresas"


def ruta_empresa_sqlite(slug: str) -> Path:
    p = dir_empresas() / f"{slug}.db"
    vieja = RAIZ / "data" / "empresas" / f"{slug}.db"
    # instalaciones que ya tenían la empresa en la carpeta de antes
    return vieja if (not p.exists() and vieja.exists()) else p


def conectar_empresa(slug: str):
    dsn = dsn_empresa(slug)
    if dsn:
        return _pool_tomar(dsn) or ConexionPG(dsn, pooled=True)
    return _conectar_sqlite(ruta_empresa_sqlite(slug))


def crear_base_empresa(slug: str) -> None:
    """Crea la base de datos de la empresa (en PostgreSQL) si no existe. SQLite se crea sola."""
    dsn = url_postgres()
    if not dsn:
        # igual que en PostgreSQL: un archivo sobrante de un borrado anterior
        # no puede pasarle sus datos a la empresa nueva que reusa el nombre
        p = ruta_empresa_sqlite(slug)
        _INICIALIZADAS.discard(str(p))
        p.unlink(missing_ok=True)
        return
    import psycopg
    base = _nombre_db(dsn)
    admin = psycopg.connect(_dsn_con_db(dsn, "postgres"), autocommit=True)
    try:
        nombre = f"{base}_e_{slug}"
        existe = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                               (nombre,)).fetchone()
        if existe:
            # Sobra de un borrado anterior que no pudo completarse: una empresa
            # nueva SIEMPRE arranca vacía, así que la tiramos y la rehacemos.
            # Si el DROP falla, NO hay que seguir como si la base ya estuviera
            # lista: eso sembraría la empresa nueva encima de datos de OTRO
            # tenant que hayan quedado en esa base residual.
            try:
                admin.execute(f'DROP DATABASE IF EXISTS "{nombre}" WITH (FORCE)')
                existe = None
            except Exception as e:
                raise RuntimeError(
                    f"No se pudo eliminar la base residual '{nombre}' antes de "
                    f"recrearla: {e}") from e
        if not existe:
            admin.execute(f'CREATE DATABASE "{nombre}"')
    finally:
        admin.close()
    # la base es nueva: descartá la marca vieja para que inicializar() corra el DDL
    _INICIALIZADAS.discard(dsn_empresa(slug))
    cerrar_pool(dsn_empresa(slug))


def eliminar_base_empresa(slug: str) -> None:
    dsn = url_postgres()
    if not dsn:
        p = ruta_empresa_sqlite(slug)
        p.unlink(missing_ok=True)
        return
    import psycopg
    base = _nombre_db(dsn)
    nombre = f"{base}_e_{slug}"
    # soltar cualquier conexión ociosa del pool a esa base (si no, el DROP falla)
    cerrar_pool(dsn_empresa(slug))
    admin = psycopg.connect(_dsn_con_db(dsn, "postgres"), autocommit=True)
    try:
        admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()", (nombre,))
        admin.execute(f'DROP DATABASE IF EXISTS "{nombre}" WITH (FORCE)')
        queda = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                              (nombre,)).fetchone()
        if queda:
            raise RuntimeError(
                f"No se pudo eliminar la base '{nombre}': sigue existiendo tras el DROP.")
    finally:
        admin.close()
    _INICIALIZADAS.discard(dsn_empresa(slug))


# (tabla, columna, definición) — se añaden si faltan en bases ya creadas.
# Sirve para SQLite y PostgreSQL (la tabla puede no existir en esa base: se ignora).
_MIGRACIONES = [
    ("documento", "asiento_auto", "INTEGER NOT NULL DEFAULT 0"),
    ("aplicacion", "asiento_auto", "INTEGER NOT NULL DEFAULT 0"),
    ("auditoria", "hash_anterior", "TEXT"),
    ("auditoria", "hash", "TEXT"),
    ("movimiento", "centro_costo", "TEXT"),
    ("retencion", "asiento_auto", "INTEGER NOT NULL DEFAULT 0"),
    # ficha del cliente (solo base de control)
    ("empresa", "dv", "INTEGER"),
    ("empresa", "tipo_persona", "TEXT DEFAULT 'juridica'"),
    ("empresa", "regimen_iva", "TEXT DEFAULT 'general'"),
    ("empresa", "regimen_renta", "TEXT DEFAULT 'ire_general'"),
    ("empresa", "mes_cierre", "INTEGER DEFAULT 12"),
    ("empresa", "actividad", "TEXT"),
    ("empresa", "email", "TEXT"),
    ("empresa", "telefono", "TEXT"),
    ("empresa", "notas", "TEXT"),
    # ficha fiscal: alimenta el calendario de vencimientos (contabilidad/vencimientos.py)
    ("empresa", "es_agente_retencion", "INTEGER NOT NULL DEFAULT 0"),
    ("empresa", "es_agente_percepcion", "INTEGER NOT NULL DEFAULT 0"),
    ("empresa", "es_agente_informacion", "INTEGER NOT NULL DEFAULT 0"),
    ("empresa", "tiene_empleados", "INTEGER NOT NULL DEFAULT 0"),
    ("empresa", "exenta_anticipo_ire", "INTEGER NOT NULL DEFAULT 0"),
    ("empresa", "inicio_actividades", "TEXT"),
    ("empresa", "obligaciones_ruc", "TEXT"),
    ("empresa", "ips_zona", "TEXT"),
    # cuenta de resultado habitual del tercero (imputación automática de facturas)
    ("tercero", "cuenta_resultado", "TEXT"),
    ("cuenta", "codigo_py", "TEXT"),
    # cuándo aprobó la SET el DE (la cancelación de una factura vence a las 48 h)
    ("documento_electronico", "aprobado_en", "TEXT"),
    # CDC de la factura electrónica recibida (evita cargarla dos veces)
    ("factura", "cdc", "TEXT"),
    # segundo factor de autenticación (TOTP), solo en la base de control
    ("usuario", "totp_secret", "TEXT"),
    ("usuario", "totp_activo", "INTEGER NOT NULL DEFAULT 0"),
    ("usuario", "totp_ultimo_paso", "INTEGER"),
    # IVA: exportación (tasa 0%, preserva crédito) vs. exenta genuina; importaciones
    # y servicios del exterior (el IVA no lo factura el proveedor local)
    ("factura", "exportacion", "REAL NOT NULL DEFAULT 0"),
    ("factura", "subtipo", "TEXT NOT NULL DEFAULT 'LOCAL'"),
    ("factura", "autoliquidar_iva", "INTEGER NOT NULL DEFAULT 0"),
    ("nota", "exportacion", "REAL NOT NULL DEFAULT 0"),
    ("factura_item", "afectacion_iva", "TEXT"),
    ("nota_item", "afectacion_iva", "TEXT"),
    ("tercero", "es_exterior", "INTEGER NOT NULL DEFAULT 0"),
    ("honorario", "monto_cobrado", "REAL"),
    # vida útil fiscal (tabla de SET), si distinta de la contable: alimenta
    # activos.reconciliacion_fiscal() para el ajuste de IRE
    ("activo_fijo", "vida_util_fiscal_meses", "INTEGER"),
    # depreciación acelerada (la columna vieja `metodo` tiene un CHECK que solo
    # admite LINEAL y SQLite no deja cambiarlo sin recrear la tabla)
    ("activo_fijo", "metodo_depreciacion", "TEXT NOT NULL DEFAULT 'LINEAL'"),
    # centro de costo de la línea de ingreso/gasto de la factura
    ("factura", "centro_costo", "TEXT"),
]


# tipos SQLite de _MIGRACIONES que en PostgreSQL deben traducirse (igual que
# hace _a_postgres() para el esquema nuevo): sin esto, una columna agregada por
# migración incremental queda en un tipo más pobre que la misma columna en una
# base creada de cero (p. ej. REAL de precisión simple para montos en guaraníes
# que fácilmente superan sus ~6-7 cifras significativas).
_TIPOS_PG = {"REAL": "DOUBLE PRECISION"}

# (tabla, nombre de constraint, condición, columna) que esquema.sql declara
# inline en una tabla nueva pero que una migración por ALTER TABLE ADD COLUMN
# no reproduce: sin esto, una base migrada queda sin la validación que sí
# tiene una base creada de cero. `columna` es la columna que valida la
# condición (se usa para construir el trigger equivalente en SQLite, más
# abajo, que no soporta agregar un CHECK a una tabla ya existente).
_CHECKS_PG = [
    ("factura", "chk_factura_subtipo",
     "subtipo IN ('LOCAL','IMPORTACION','SERVICIO_EXTERIOR')", "subtipo"),
    ("factura_item", "chk_factura_item_afectacion",
     "afectacion_iva IS NULL OR afectacion_iva IN ('GRAVADA','EXENTA','EXPORTACION')", "afectacion_iva"),
    ("nota_item", "chk_nota_item_afectacion",
     "afectacion_iva IS NULL OR afectacion_iva IN ('GRAVADA','EXENTA','EXPORTACION')", "afectacion_iva"),
    ("activo_fijo", "chk_activo_metodo_dep",
     "metodo_depreciacion IN ('LINEAL','SALDO_DECRECIENTE','SUMA_DIGITOS')", "metodo_depreciacion"),
]


def _estado_pg(con) -> tuple[set, dict, set]:
    """(tablas, {(tabla, columna): tipo}, nombres de constraints) del esquema actual.
    Si no se puede leer, devuelve conjuntos vacíos y se intenta todo (como antes)."""
    try:
        tablas = {r[0] for r in con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")}
        columnas = {(r[0], r[1]): (r[2] or "").lower() for r in con.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = current_schema()")}
        constraints = {r[0] for r in con.execute(
            "SELECT c.conname FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
            "WHERE n.nspname = current_schema()")}
        con.commit()
        return tablas, columnas, constraints
    except Exception:  # noqa: BLE001
        con.rollback()
        return set(), {}, set()


# Tope de espera de un bloqueo durante una migración al arrancar.
_LOCK_TIMEOUT_MIGRACION = os.environ.get("ARANDUKA_LOCK_TIMEOUT_MIGRACION", "10s")


def _alter_pg(con, sql: str) -> None:
    """Un ALTER con tope de espera: si otra sesión tiene la tabla ocupada, se
    saltea (se reintenta en el próximo arranque) en vez de colgar el arranque."""
    try:
        con.execute(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT_MIGRACION}'")
        con.execute(sql)
        con.commit()
    except Exception as e:  # noqa: BLE001 (tabla inexistente, constraint repetido, bloqueo)
        con.rollback()
        if "lock timeout" in str(e).lower() or "bloqueo" in str(e).lower():
            print(f"[migrar] tabla ocupada, se reintenta en el próximo arranque: {sql[:120]}")


def _ddl_pg(con, script: str) -> None:
    """El esquema sentencia por sentencia, cada una con tope de espera de bloqueo.
    `CREATE INDEX IF NOT EXISTS` bloquea la tabla aunque el índice ya exista: si
    otra sesión la está escribiendo, se saltea (ya existe; si faltara, se crea en
    el próximo arranque) en vez de colgar. Cualquier otro error se propaga."""
    con.commit()
    for stmt in _split_sentencias(script):
        try:
            con._con.execute(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT_MIGRACION}'")
            con._con.execute(stmt)
            con.commit()
        except Exception as e:  # noqa: BLE001
            con.rollback()
            if "lock timeout" not in str(e).lower() and "lock_timeout" not in str(e).lower()                     and "bloqueo" not in str(e).lower():
                raise
            print(f"[esquema] tabla ocupada, se saltea por ahora: {stmt[:100]}")


def _migrar(con) -> None:
    """Migraciones incrementales de columnas para bases ya existentes."""
    es_pg = getattr(con, "tipo", "sqlite") == "postgresql"
    if es_pg:
        # Solo se ALTERA lo que falta. Un ALTER TABLE pide un bloqueo exclusivo
        # de la tabla AUNQUE no cambie nada (ADD COLUMN IF NOT EXISTS, ALTER TYPE
        # al mismo tipo, ADD CONSTRAINT ya existente): con la instancia anterior
        # todavía atendiendo usuarios durante un deploy, el arranque nuevo quedaba
        # esperando esos bloqueos y Render lo cortaba ("Timed out", sin puerto).
        tablas, columnas, constraints = _estado_pg(con)
        for tabla, columna, definicion in _MIGRACIONES:
            if tablas and tabla not in tablas:
                continue                              # la tabla no existe en esta base
            definicion_pg = definicion
            for sqlite_t, pg_t in _TIPOS_PG.items():
                definicion_pg = re.sub(rf"\b{sqlite_t}\b", pg_t, definicion_pg)
            tipo_actual = columnas.get((tabla, columna))
            if tipo_actual is None:
                _alter_pg(con, f"ALTER TABLE {tabla} ADD COLUMN IF NOT EXISTS {columna} {definicion_pg}")
            elif definicion_pg != definicion and tipo_actual == "real":
                # quedó como REAL de una corrida vieja de esta migración: ensanchar
                _alter_pg(con, f"ALTER TABLE {tabla} ALTER COLUMN {columna} TYPE DOUBLE PRECISION")
        for tabla, nombre, condicion, _columna in _CHECKS_PG:
            if (not tablas or tabla in tablas) and nombre not in constraints:
                _alter_pg(con, f"ALTER TABLE {tabla} ADD CONSTRAINT {nombre} CHECK ({condicion})")
        return
    for tabla, columna, definicion in _MIGRACIONES:
        try:
            cols = {r["name"] for r in con.execute(f"PRAGMA table_info({tabla})")}
        except Exception:
            continue
        if cols and columna not in cols:
            con.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}")
    # SQLite no soporta agregar un CHECK a una tabla ya existente (haría falta
    # recrearla): se reproduce la misma validación con un trigger, que sí se
    # puede agregar sin tocar la tabla ni sus datos. Sin esto, una base SQLite
    # migrada (a diferencia de una creada de cero, o de Postgres vía
    # ALTER TABLE ADD CONSTRAINT arriba) aceptaba valores que el esquema
    # rechaza en cualquier otro caso.
    for tabla, nombre, condicion, columna in _CHECKS_PG:
        try:
            cols = {r["name"] for r in con.execute(f"PRAGMA table_info({tabla})")}
        except Exception:
            continue
        if not cols or columna not in cols:
            continue
        condicion_new = re.sub(rf"\b{columna}\b", f"NEW.{columna}", condicion)
        for evento in ("INSERT", "UPDATE"):
            con.execute(
                f"CREATE TRIGGER IF NOT EXISTS trg_{nombre}_{evento.lower()} "
                f"BEFORE {evento} ON {tabla} WHEN NOT ({condicion_new}) "
                f"BEGIN SELECT RAISE(ABORT, '{nombre}'); END")


_INICIALIZADAS: set[str] = set()


def inicializar(con, forzar: bool = False) -> None:
    es_pg = getattr(con, "tipo", "sqlite") == "postgresql"
    clave = getattr(con, "_dsn", None) or (url_postgres() if es_pg else str(ruta_db()))
    if es_pg and not forzar and clave in _INICIALIZADAS:
        # marcada como lista, pero comprobamos que el esquema realmente exista:
        # tras recrear una base con el mismo DSN la marca queda obsoleta.
        try:
            con.execute("SELECT 1 FROM cuenta LIMIT 1").fetchone()
            return  # todo en orden, no repetimos el DDL
        except Exception:
            _INICIALIZADAS.discard(clave)   # la base está vacía: reinicializar
    esquema = ESQUEMA.read_text(encoding="utf-8")
    # migrar ANTES del DDL: agrega columnas nuevas a tablas existentes para que
    # las claves foráneas diferidas (PostgreSQL) no fallen al referenciarlas.
    _migrar(con)
    if es_pg:
        _ddl_pg(con, _a_postgres(esquema))
    else:
        con.executescript(esquema)
    _migrar(con)
    con.commit()
    from . import config
    config.poblar_defaults(con)
    # plan de cuentas base. La base de CONTROL (multiempresa) no lleva
    # contabilidad; el plan se siembra solo en las bases de empresa (DSN con
    # sufijo `_e_<slug>`), en SQLite mono-base, o cuando se fuerza (alta de empresa).
    base_pg = url_postgres() or ""
    es_control = bool(es_pg and base_pg and "_e_" not in (clave or "").replace(base_pg, "", 1))
    if not es_control:
        try:
            from .plan_base import PLAN_BASE
            codigos = [x[0] for x in PLAN_BASE]
            marcas = ",".join("?" for _ in codigos)
            hay = {r[0] for r in con.execute(
                f"SELECT codigo FROM cuenta WHERE codigo IN ({marcas})", codigos)}
            if len(hay) < len(codigos):     # vacía -> siembra todo; parcial -> completa
                from . import cuentas
                cuentas.cargar_plan(con, PLAN_BASE)
                con.commit()
        except Exception:
            pass
    # numeración paraguaya de presentación: completa solo las que faltan (no pisa
    # un código PY que el usuario haya cambiado). Va fuera del `if` de arriba
    # porque una base con plan sembrado por otra vía (o sin sufijo `_e_`) también
    # tiene que recibirla; en la base de control no hay cuentas y no hace nada.
    try:
        from .plan_base import CODIGO_PY, CODIGO_PY_V1
        for cod, py in CODIGO_PY.items():
            # vacío, o todavía con la numeración v1.101 sin cambios a mano -> la del
            # manual del estudio (dic. 2026)
            con.execute("UPDATE cuenta SET codigo_py = ? WHERE codigo = ? "
                        "AND (codigo_py IS NULL OR codigo_py = ?)",
                        (py, cod, CODIGO_PY_V1.get(cod, py)))
        con.commit()
    except Exception:
        con.rollback()
    if clave:
        _INICIALIZADAS.add(clave)


def auditar(con, accion: str, entidad: str,
            entidad_id: str | int | None = None, detalle: str | None = None,
            usuario: str = "sistema") -> None:
    """Registra un evento de auditoría encadenado por hash (tamper-evident).

    Conocido y sin resolver: el SELECT del último hash + el INSERT que lo
    encadena no son atómicos, así que dos transacciones concurrentes sobre la
    MISMA base (dos operaciones del mismo cliente casi al mismo tiempo) pueden
    leer el mismo "último hash" antes de que cualquiera confirme y encadenar
    su fila al mismo padre. Se intentó corregir con un reintento basado en que
    `id` quedara contiguo al último leído, pero el id lo asigna una SEQUENCE
    de PostgreSQL que NO es transaccional: cualquier rollback anterior en esta
    tabla dentro de la misma sesión (algo habitual, p. ej. en los tests de
    "falla a mitad no deja huérfano") deja huecos en `id` sin que haya
    existido ninguna carrera real, y el reintento fallaba siempre en
    PostgreSQL. Se revierte a la versión simple hasta tener un mecanismo que
    no dependa de la contigüidad de `id` (p. ej. un índice único sobre
    `hash_anterior` + reintento con SAVEPOINT en vez de rollback completo,
    para no deshacer el trabajo del llamador que todavía no comiteó).
    """
    if usuario == "sistema":
        usuario = USUARIO_ACTUAL.get()
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    eid = str(entidad_id) if entidad_id is not None else None
    prev = con.execute("SELECT hash FROM auditoria ORDER BY id DESC LIMIT 1").fetchone()
    hash_anterior = (prev[0] if prev else "") or ""
    payload = "|".join([ts, usuario, accion, entidad, eid or "", detalle or "", hash_anterior])
    h = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    con.execute(
        "INSERT INTO auditoria (ts, usuario, accion, entidad, entidad_id, detalle, "
        "hash_anterior, hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (ts, usuario, accion, entidad, eid, detalle, hash_anterior, h),
    )
