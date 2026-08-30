# Entrega al cliente y actualizaciones

Objetivo: entregar Aranduka a un cliente y, cuando pida un cambio, arreglarlo desde
tu equipo y que se actualice **solo** donde el cliente lo usa.

## Idea general (la más simple y la recomendada)

**Una sola instalación, en la nube, y el cliente entra por el navegador.**

```
Tu PC (desarrollo)  ──git push──►  GitHub  ──deploy automático──►  Servidor (nube)
                                                                      ▲
                                                          el cliente entra por
                                                          https://contabilidad.sucliente.com
```

- El cliente **no instala nada**: abre una dirección web y usa el sistema.
- Vos cambiás el código en tu PC, hacés `git push`, y en ~2 minutos el servidor
  se reconstruye y publica la versión nueva.
- La **base de datos está aparte** del código (PostgreSQL administrado o un volumen):
  las actualizaciones **nunca tocan los datos del cliente**. El esquema se migra solo
  al arrancar.
- La interfaz **avisa al cliente** cuando hay versión nueva: aparece abajo
  "🔄 Hay una versión nueva del sistema — Actualizar ahora". (Endpoint `/version`.)

## Paso a paso (una sola vez)

### 1. Poné el código en git

```bash
cd "proyecto contable"
git init
git add -A
git commit -m "Aranduka 1.1.0"
```

Creá un repositorio **privado** en GitHub (o GitLab) y subilo:

```bash
git remote add origin https://github.com/TU-USUARIO/aranduka.git
git branch -M main
git push -u origin main
```

> `.gitignore` ya excluye `data/` y los backups, así que no se sube ninguna base de datos.

### 2. Elegí dónde hospedarlo (todos tienen plan gratuito o muy barato)

| Servicio | Cómo funciona | Base de datos |
|----------|---------------|---------------|
| **Render** | Conectás el repo → detecta el `Dockerfile` → deploy en cada push | PostgreSQL administrado (gratis 90 días, luego ~7 USD) |
| **Railway** | Igual, con crédito mensual gratuito | PostgreSQL incluido |
| **Fly.io** | `fly launch` usa el `Dockerfile` | Postgres de Fly o Neon/Supabase |
| **Un VPS** (Hetzner, DigitalOcean, ~5 USD) | `docker compose up -d` + un webhook o `git pull` en cada push | El contenedor `db` del compose |

Configuración en el panel del servicio:

- **Variable `DATABASE_URL`** = la connection string de PostgreSQL (`postgresql://…`).
- **Variable `ARANDUKA_BUILD`** = el commit de git (Render/Railway lo ofrecen como
  `$RENDER_GIT_COMMIT` / `$RAILWAY_GIT_COMMIT_SHA`). Sirve para que el aviso de
  "versión nueva" sea exacto.
- Puerto: `8000`.

### 3. Primer arranque

El contenedor crea el esquema y el plan de cuentas solo. Después:

```bash
# crear el usuario administrador y activar la seguridad (desde tu PC, apuntando al server)
DATABASE_URL="postgresql://…" python -m scripts.cli crear-usuario admin "Nombre" ADMIN "clave-larga"
DATABASE_URL="postgresql://…" python -c "from contabilidad import conectar,config; config.set(conectar(),'seguridad_activa','1')"
```

Cargá los datos reales del cliente por la pestaña **Importar / Migración**
(plan de cuentas, clientes/proveedores, saldos iniciales) o dejá el plan base.

### 4. Dominio y HTTPS

- Podés usar la dirección que da el servicio (`aranduka-abc.onrender.com`), o
- comprar un dominio y apuntar `contabilidad.tucliente.com` al servicio (los tres
  dan HTTPS automático).

## El día a día: el cliente pide un cambio

```bash
# en tu PC
git pull                       # traé lo último (por si tocaste desde otro lado)
# ... hacés el cambio ...
pytest                          # que no se rompa nada
# subí la versión en el archivo VERSION (p. ej. 1.1.0 -> 1.1.1)
git add -A && git commit -m "agrega X que pidió el cliente"
git push
```

- El servicio detecta el push, reconstruye y publica en ~1–3 minutos.
- El cliente ve el aviso "versión nueva" y toca **Actualizar ahora** (o recarga).
- **Los datos siguen intactos.** Si el cambio agrega una columna nueva, se aplica
  sola al arrancar (`db._MIGRACIONES` / `inicializar`).

### Si algo sale mal

- En Render/Railway: botón **"Rollback"** a la versión anterior.
- O `git revert <commit> && git push`.
- Los backups: el proveedor de PostgreSQL los hace solos; además podés bajar uno
  con `aranduka backup` (si tenés `pg_dump`).

## Variante: el cliente quiere tenerlo en SU computadora (sin internet)

Sirve para un solo puesto. Se pierde el "se actualiza solo": hay que empujar cada
actualización.

1. Instalás Python + el paquete en la PC del cliente, o le pasás **Docker Desktop**
   y el `docker-compose.yml`. Base de datos: SQLite (un archivo) o el contenedor
   `db` del compose.
2. Para actualizar: `git pull && pip install -e . ` (o `docker compose pull && docker compose up -d`),
   con `pip install -e .` la carpeta queda "enganchada" al repo y `git pull` alcanza.
3. Se puede automatizar con una tarea programada de Windows que haga `git pull`
   cada noche y reinicie el servicio.

Para varios puestos en la misma oficina: PostgreSQL en una PC/servidor local y las
demás se conectan por `DATABASE_URL` (ver `docs/despliegue.md` §5). En ese caso solo
actualizás **el servidor** y todos ven el cambio.

## Resumen

| Necesidad | Solución |
|-----------|----------|
| Entregar el sistema | Hospedarlo una vez; el cliente entra por el navegador |
| Arreglar desde tu PC | Cambiás el código → `git push` |
| Que se actualice solo | El hosting redepliega en cada push; la interfaz avisa al cliente |
| No perder datos | La base de datos está aparte; el esquema se migra solo |
| Varios puestos | PostgreSQL central; se actualiza un solo lugar |
