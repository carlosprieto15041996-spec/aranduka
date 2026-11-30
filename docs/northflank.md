# Pasar de Render a Northflank (gratis y sin dormirse)

El plan free de Render **duerme el servicio tras ~15 min sin tráfico** y la
primera visita tarda ~1 minuto. `keepalive.yml` no alcanza: GitHub corre los
cron programados con atraso (en la práctica, cada varias horas en vez de cada
10 min), así que el servicio igual se duerme.

**Northflank** (plan *Sandbox*, gratis) da 2 servicios *always-on*, sin
dormirse. La app no cambia: Northflank corre **la misma imagen** que hoy usa
Render (`ghcr.io/carlosprieto15041996-spec/aranduka`) y la base sigue en
**Neon** (misma `DATABASE_URL`, no hay que migrar datos).

Mientras no se configure, todo sigue igual en Render: el paso de Northflank de
`deploy.yml` se omite solo.

---

## 1. Crear la cuenta y el servicio (una sola vez)

1. Entrá a https://app.northflank.com/signup (podés usar GitHub). Puede pedir
   verificar una tarjeta: no cobra en el plan Sandbox.
2. **Create project** → nombre `aranduka`, la región más cercana disponible.
3. Si el paquete de ghcr.io es **privado**: en GitHub creá un token clásico con
   permiso `read:packages`; en Northflank → *Team settings → Registry
   credentials* → *Add* → registro `ghcr.io`, usuario
   `carlosprieto15041996-spec`, contraseña = ese token. Anotá el **ID** de la
   credencial. (Si el paquete es público, saltear este paso.)
4. En el proyecto → **Create service → Deployment service** (no "Combined"):
   - *External image*: `ghcr.io/carlosprieto15041996-spec/aranduka:latest`
     (+ la credencial del paso 3 si la creaste).
   - *Plan*: el gratuito (Sandbox).
   - *Networking → Ports*: `8000`, HTTP, **público**.
   - *Health check*: HTTP `GET /version` en el puerto 8000.
5. *Environment* del servicio — copiar las mismas variables que tiene Render:

   | Variable | Valor |
   |---|---|
   | `PORT` | `8000` |
   | `DATABASE_URL` | la connection string de Neon (la misma de Render) |
   | `ARANDUKA_SEGURIDAD_ACTIVA` | `1` |
   | `ARANDUKA_CRON_TOKEN` | el mismo token que en Render |
   | `ARANDUKA_GEMINI_API_KEY` | la misma de Render |
   | `ARANDUKA_OCR_API_KEY` / `ARANDUKA_OCR_WORKSPACE` | las mismas de Render (si están) |
   | `ARANDUKA_GROQ_API_KEY` / `ARANDUKA_OPENROUTER_API_KEY` / `ARANDUKA_MISTRAL_API_KEY` | las mismas de Render (si están) |
   | `ARANDUKA_CONFIAR_CF` | `0` (en Northflank no hay Cloudflare delante: el encabezado `CF-Connecting-IP` lo podría inventar cualquiera) |
   | `ARANDUKA_PROXY_SALTOS` | `1` (la IP real del visitante es la última de `X-Forwarded-For`; confirmarlo con `/estudio/diagnostico-ip`) |

6. Deploy. Northflank da una URL tipo `https://p01--aranduka--xxxx.code.run`.
   Probar `https://…/version` y entrar con el usuario de siempre (la base es la
   misma).

## 2. Que cada push se despliegue solo

En GitHub → repo `aranduka` → *Settings → Secrets and variables → Actions*:

| Tipo | Nombre | Valor |
|---|---|---|
| Secret | `NORTHFLANK_TOKEN` | Northflank → *Team settings → API → Create token* (permiso de actualizar servicios) |
| Variable | `NORTHFLANK_PROJECT` | ID del proyecto (`aranduka`) |
| Variable | `NORTHFLANK_SERVICE` | ID del servicio |
| Variable | `NORTHFLANK_REGISTRY_CREDENTIALS` | ID de la credencial del paso 1.3 (vacío si el paquete es público) |

Con eso, `deploy.yml` (después de CI verde) le pasa a Northflank la imagen del
commit (`…/aranduka:<sha>`) y Northflank la despliega.

## 3. Cambiar la dirección que usan los workflows

Variable de repo `ARANDUKA_URL` = la URL de Northflank. La usan
`avisos.yml` (recordatorios por email) y `keepalive.yml`.

## 4. Apagar Render (cuando Northflank ande bien unos días)

1. Borrar el secret `RENDER_DEPLOY_HOOK` (el paso de Render se omite solo).
2. Deshabilitar el workflow *Mantener Render despierto* (Actions → el workflow
   → `···` → *Disable workflow*); con Northflank no hace falta.
3. Suspender el servicio `aranduka-app` en Render.

La base en Neon no se toca en ningún paso.

## Si algo falla

- **El paso "Desplegar en Northflank" da 401/403**: el token venció o no tiene
  permiso → crear otro y actualizar `NORTHFLANK_TOKEN`.
- **El servicio no arranca / "image pull failed"**: el paquete es privado y
  falta la credencial (paso 1.3) o el token de GitHub venció.
- **Volver atrás**: en Northflank → servicio → *Deployments* → elegir una
  imagen anterior; o volver a usar Render (sigue funcionando hasta el paso 4).
