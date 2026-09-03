# Aranduka en una computadora del estudio

Corré Aranduka en una PC local, conectada a la **misma base de datos que
producción** (Neon). Sirve para tenerlo rápido en el estudio y como respaldo si
Render se cae.

## Una sola vez

1. Instalá **Docker Desktop**: <https://www.docker.com/products/docker-desktop/>
   (abrilo y esperá a que diga *running*).
2. Instalá **Git**: <https://git-scm.com/download/win>
3. Cloná el proyecto (o copiá la carpeta) y entrá a ella.
4. Para usar la misma base que producción: copiá `.env.ejemplo` como `.env` y pegá
   en `DATABASE_URL` la connection string de Neon
   (Render → servicio → *Environment* → `DATABASE_URL`, o el panel de Neon).
   - Si **no** creás el `.env`, la copia local usa su propia base SQLite separada.

## Uso diario

| Acción | Archivo (doble clic) |
|---|---|
| Arrancar el servidor | `arrancar.bat` |
| Apagarlo | `apagar.bat` |
| Actualizar a la última versión | `actualizar.bat` |

Con el servidor arriba:

- En esa PC: <http://localhost:8000/ui/>
- Desde otra PC del estudio: `http://<ip-de-esa-pc>:8000/ui/`
  (`arrancar.bat` te muestra la IP).

## Reglas para que no se pise con producción

- **La base es una sola (Neon).** Cargues desde donde cargues, los datos son los
  mismos. No hay que sincronizar nada.
- **Los emails de vencimientos los manda solo Render.** La copia local arranca con
  `ARANDUKA_CRON_TOKEN` vacío justamente para no mandar duplicados.
- **Mantené la versión al día** con `actualizar.bat` cuando haya cambios
  (Render se actualiza solo con cada push).

## Acceso desde afuera del estudio (opcional)

Para entrar desde el celular o desde casa sin abrir puertos del router, usá
**Cloudflare Tunnel** (gratis): instala `cloudflared`, `cloudflared tunnel --url
http://localhost:8000` y te da una URL `https://…` temporal; para una URL fija se
configura un túnel con nombre. (Pedir ayuda para esto la primera vez.)
