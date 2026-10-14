# Aranduka — Guía de despliegue

## 1. Instalación local (desarrollo)

```bash
cd "proyecto contable"                 # carpeta del proyecto
python -m pip install -e ".[dev]"     # instala el paquete + pytest
aranduka init                         # crea data/contabilidad.db + plan de cuentas
aranduka demo                         # (opcional) datos de ejemplo
aranduka serve --port 8000            # interfaz web en http://127.0.0.1:8000/
pytest                                # 130 pruebas
```

`aranduka` es el punto de entrada (`scripts/cli.py`); `contable` sigue funcionando
como alias. Acepta además cualquier subcomando de reportes:
`aranduka balance-general`, `aranduka resumen-iva`, etc.

## 2. Puesta en producción con Docker

```bash
docker compose up -d --build          # API + web en el puerto 8000, datos en un volumen
docker compose --profile backup up -d # añade el contenedor de copia diaria
```

- La base de datos vive en el volumen `aranduka-data` (`/data/contabilidad.db`).
- Las copias se escriben en `./data/backups` del host.
- Primer arranque: el contenedor crea la base y el plan de cuentas automáticamente.

Crear el usuario administrador y activar la seguridad:

```bash
docker compose exec aranduka aranduka crear-usuario admin "Administrador" ADMIN "una-clave-larga"
docker compose exec aranduka python -c "from contabilidad import conectar,config; config.set(conectar(),'seguridad_activa','1')"
```

Con `seguridad_activa = 1`, toda petición a la API necesita `Authorization: Bearer <token>`
(obtenido en `POST /auth/login`) y el rol se comprueba por operación.

## 3. Despliegue sin Docker (servidor Linux)

```bash
python -m pip install .
export CONTABILIDAD_DB=/var/lib/aranduka/contabilidad.db
aranduka init
uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2
```

Detrás de un proxy inverso (nginx/Caddy) con TLS. Ejemplo de unidad systemd en
`docs/aranduka.service` (ajustar rutas).

## 4. Copias de seguridad programadas

- **Docker**: contenedor `backup` del compose (perfil `backup`).
- **Linux (cron)**: `0 23 * * * cd "/ruta/proyecto contable" && python -m scripts.backup_programado`
- **Windows (Programador de tareas)**: programa `pythonw`, argumentos `-m scripts.backup_programado`,
  "Iniciar en" la carpeta del proyecto.

`scripts/backup_programado.py` crea una copia comprimida verificada y conserva las
30 más recientes. Restaurar: `python -m scripts.reportes` no cubre restore;
usar la API `POST`… o desde Python:

```python
from contabilidad import backups
backups.restaurar("contabilidad-AAAAMMDD-HHMMSS-auto.db.gz", confirmar=True)
```

## 5. Base de datos: SQLite o PostgreSQL (las dos gratis)

Aranduka funciona con dos motores. **No hace falta pagar nada en ninguno de los dos casos.**

| | SQLite (por defecto) | PostgreSQL |
|---|---|---|
| Configuración | ninguna — un archivo `.db` | una URL de conexión |
| Ideal para | **una sola PC** (un contador) | **varias PC en red** o **acceso por internet / sucursales** |
| Costo | $0 siempre | $0 (software libre; hay capas gratuitas en la nube) |
| Copias | `aranduka backup` (incluido) | `pg_dump` o las copias automáticas del proveedor |

Se elige con la variable de entorno **`DATABASE_URL`**:

```bash
# sin DATABASE_URL  -> SQLite (data/contabilidad.db)
export DATABASE_URL="postgresql://usuario:clave@host:5432/aranduka"   # -> PostgreSQL
pip install "psycopg[binary]"      # driver (o: pip install ".[postgres]")
aranduka init                      # crea el esquema en PostgreSQL
```

### Opción A — PostgreSQL en una PC de la oficina (red local)

1. Instalar PostgreSQL en un equipo que quede prendido (el "servidor").
2. Crear la base y un usuario:
   ```sql
   CREATE DATABASE aranduka;
   CREATE USER aranduka WITH PASSWORD 'una-clave';
   GRANT ALL PRIVILEGES ON DATABASE aranduka TO aranduka;
   ```
3. En `postgresql.conf`: `listen_addresses = '*'`; en `pg_hba.conf` permitir la red local
   (p. ej. `host all all 192.168.1.0/24 scram-sha-256`). Reiniciar PostgreSQL.
4. En cada PC que use Aranduka:
   `DATABASE_URL=postgresql://aranduka:una-clave@192.168.1.10:5432/aranduka`
5. O más simple, con Docker en el servidor: `docker compose --profile pg up -d`
   (levanta PostgreSQL + Aranduka; datos en el volumen `aranduka-pg`).

### Opción B — PostgreSQL en la nube con capa gratuita (acceso por internet)

Servicios con plan gratuito suficiente para una PyME (sin tarjeta o sin cargo):

| Proveedor | Capa gratuita (aprox.) | Notas |
|-----------|------------------------|-------|
| **Neon** | 0,5 GB, se “duerme” al no usarse | copias automáticas, branching |
| **Supabase** | 0,5 GB, 2 proyectos | incluye panel y auth propios (no usados aquí) |
| **Railway** | crédito mensual gratuito | también puede hospedar la app |

1. Crear el proyecto en el proveedor y copiar la *connection string* (`postgresql://…`).
2. `export DATABASE_URL="postgresql://…?sslmode=require"` (los proveedores piden SSL).
3. `pip install ".[postgres]"` y `aranduka init`.
4. Publicar la app (Railway, Render, Fly.io, o un VPS) con esa misma `DATABASE_URL`.

Las copias de seguridad quedan a cargo del proveedor (todos los de arriba las hacen
solos); igual podés bajar una con `aranduka backup` si tenés `pg_dump` instalado.

### Migrar de SQLite a PostgreSQL

```bash
aranduka backup                     # copia de la base SQLite actual (por las dudas)
export DATABASE_URL="postgresql://…"
aranduka init                       # crea el esquema vacío en PostgreSQL
# volcar los datos: exportá desde la interfaz (Importar / Migración) y reimportá,
# o pedí el script de migración de datos.
```

## 6. Configuración (tabla `parametro`)

| Clave | Por defecto | Uso |
|-------|-------------|-----|
| `moneda` / `moneda_decimales` | `PYG` / `0` | moneda del sistema |
| `py_salario_minimo` | `2798309` | jornal mínimo legal (actualizar por decreto) |
| `py_ips_obrero` / `py_ips_patronal` | `0.09` / `0.165` | aportes IPS |
| `py_iva_general` | `0.10` | IVA general |
| `fe_ruc`, `fe_dv`, `fe_timbrado`, … | demo | datos del emisor para SIFEN |
| `fe_ambiente` | `test` | `test` / `produccion` |
| `seguridad_activa` | `0` | `1` exige autenticación y permisos en la API |

`config.set(con, clave, valor)` o `PUT /parametros/{clave}`.

## 7. Entrega al cliente y actualizaciones

Ver **`docs/entrega.md`**: cómo hospedarlo una vez, que el cliente entre por el
navegador y que cada `git push` se publique solo. La interfaz avisa de la versión
nueva (endpoint `/version`, archivo `VERSION`). Blueprint de Render en `render.yaml`. Migrar la DB a Neon (gratis permanente): `docs/neon.md`. Alternativa gratis que no se duerme: `docs/northflank.md`.

## 8. Pendiente para producción real

- **Factura electrónica**: implementar un `Transmisor` real (firma XAdES con el
  certificado del emisor + web service de la SET). El actual (`TransmisorSimulado`)
  solo aprueba localmente.
- **Base de datos**: SQLite para una PC; PostgreSQL para red o nube (ver punto 5).
  Ambos motores ya están soportados; el juego de pruebas corre contra los dos.
- **Cifrado en reposo** del volumen de datos y de las copias.
