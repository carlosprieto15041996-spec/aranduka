# Runbook — Aranduka en producción

Qué hacer cuando algo anda mal en `https://aranduka-app.onrender.com`. Para
entender el *por qué* de cada pieza, ver [ARCHITECTURE.md](ARCHITECTURE.md).
Para instalar/configurar desde cero, `docs/despliegue.md`.

**Datos de la infraestructura actual:**
- App: Render, servicio `aranduka-app` (`srv-dabfpsajnfac73aj9aa0`), plan
  **free** — se duerme tras ~15 min sin tráfico (mitigado por
  `keepalive.yml`, que igual puede fallar si Render está caído de verdad).
- Base de datos: **Neon** (PostgreSQL), región Oregon. Una base de control +
  una por empresa cliente (`<base>_e_<slug>`).
- Deploy: imagen Docker en `ghcr.io/carlosprieto15041996-spec/aranduka` — NO
  es autodeploy de Render por git; la publica `deploy.yml` solo si "CI" pasó.
- Repo: `github.com/carlosprieto15041996-spec/aranduka` (privado).

---

## El sitio no responde / 502-503

1. `curl -m 10 https://aranduka-app.onrender.com/version` — si tarda ~30-60 s
   y después responde, era el plan free "despertando" (normal, no es
   incidente). Si sigue sin responder después de despertar:
2. Panel de Render → servicio `aranduka-app` → pestaña **Logs** — buscar el
   error real (excepción en el arranque, falla de conexión a Neon, etc.).
3. Revisar si **Neon** está arriba: panel de Neon → el proyecto → estado de
   la base. Neon free también puede "dormir" o tener un límite de cómputo
   agotado.
4. Si el problema es la imagen actual: **Rollback** desde el panel de Render
   (Deploys → elegir el deploy anterior → Redeploy), o disparar de nuevo
   manualmente el workflow **"Construir y publicar imagen"** (Actions →
   Run workflow) apuntado a un commit anterior bueno.
5. `gh run list -w CI -L 5` y `gh run list -w "Construir y publicar imagen" -L 5`
   para ver si el último push realmente terminó en verde y se desplegó.

## Un push no se refleja en producción

El pipeline es: push → CI (4 jobs) → si CI pasa → build+push de imagen a
ghcr.io → deploy hook de Render. Si algo no llegó:

1. `gh run list -w CI -L 3` — ¿el run de ese commit terminó en verde? Si
   está rojo, el deploy **nunca se dispara** (a propósito). Ver el job que
   falló con `gh run view <id> --log-failed`.
2. Si CI está verde, `gh run list -w "Construir y publicar imagen" -L 3` —
   ¿corrió? ¿terminó bien el paso "Disparar redeploy en Render"?
3. Si la imagen se publicó pero Render no la tomó: el secret
   `RENDER_DEPLOY_HOOK` pudo vencer o borrarse — repetirlo a mano desde el
   panel de Render (Settings → Deploy Hook → copiar URL nueva → actualizar
   el secret en GitHub) o, mientras tanto, apretar **Manual Deploy** en Render
   eligiendo la imagen `:latest`.
4. `curl https://aranduka-app.onrender.com/version` — comparar contra el
   archivo `VERSION` del commit que se esperaba ver.

## CI en rojo

- `test` (SQLite o PostgreSQL): correr `pytest -q` local primero; si solo
  falla el leg de PostgreSQL, sospechar del traductor SQL (`contabilidad/db.py`,
  ver ARCHITECTURE.md §3) — algo escribió SQL que el traductor no cubre.
- `front`: `node --test web/*.test.js` local.
- `e2e`: `npx playwright test` local (necesita `npx playwright install
  chromium` una vez); revisar el artefacto `playwright-report` que sube el
  job si falló en CI y no localmente (puede ser un timing distinto).
- `docker`: build local con `docker build -t aranduka .` para reproducir.

## Gemini (OCR) está lento o devuelve 429/503

Ya pasó varias veces (2026-09) — normalmente es Google, no el código:

1. Confirmar mirando el log del servicio (`[OCR] motor=... conf=...`) si
   está cayendo a Tesseract (motor local, funciona pero sin IA) — el sistema
   sigue operable, solo pierde precisión de lectura.
2. `_gemini_campos` ya reintenta una vez a los 3 s ante 503 y escala de
   `gemini-flash-lite-latest` a `gemini-flash-latest` si la confianza es
   baja — no hace falta tocar código para una degradación pasajera.
3. Si persiste más de un rato: sumar cupo gratis sin tocar código —
   - más claves de Gemini en `ARANDUKA_GEMINI_API_KEY`, separadas por coma
     (se reparten por turno; cada clave tiene su propio cupo);
   - otras IA gratis que toman la foto cuando Gemini no tiene cupo y opinan
     cuando una lectura sale dudosa (`ocr_consenso`: `dudosa` por defecto,
     `siempre` o `nunca`):
     `ARANDUKA_GROQ_API_KEY`, `ARANDUKA_OPENROUTER_API_KEY`,
     `ARANDUKA_MISTRAL_API_KEY` (también aceptan varias claves con coma; los
     modelos se cambian con `ARANDUKA_<PROVEEDOR>_MODELOS` si alguno se retira);
   - o confirmar saldo en Anthropic (`ARANDUKA_OCR_API_KEY`), el respaldo pago.
   `/estudio/diagnostico-ocr` → `ias_ocr` muestra cuántas claves/modelos
   tiene cada IA y cuántos están "en espera" por 429 ahora mismo.
   El tope de fotos por IP es `ARANDUKA_OCR_LIMITE` (por defecto 60 cada 5 min).
4. Si hace falta apagar la IA del todo (por costo o por una falla rara):
   `config.set(con, "ocr_ia_activo", "0")` — el sistema cae a Tesseract, la
   carga de facturas sigue andando, solo sin lectura automática.

## Un usuario perdió su dispositivo de MFA (no puede loguearse)

1. Confirmar la identidad del usuario por otro canal (no es un endpoint que
   deba usarse a pedido de un mensaje sin verificar).
2. Un ADMIN llama `PUT /usuarios/{id}/mfa` (con su propio token) — apaga el
   MFA de ese usuario. Vuelve a entrar solo con su contraseña.
3. El usuario puede reactivar su MFA cuando quiera desde
   `POST /auth/mfa/iniciar` + `/auth/mfa/confirmar` (mismo flujo de alta).
4. Si además olvidó la contraseña: un ADMIN la resetea con
   `PUT /usuarios/{id}/clave` (ver README "Seguridad, auditoría y copias").

## 429 "Demasiadas solicitudes" de más (falso positivo)

`LimiteIP` (`contabilidad/ratelimit.py`) es por IP y vive en memoria del
proceso — una oficina entera detrás del mismo NAT puede toparlo si varias
personas están activas a la vez (login: 30 solicitudes/5 min; OCR: 20/5 min,
ambos por IP). No hay endpoint para "desbloquear" a mano: el contador se
libera solo, esperando la ventana (como mucho 5 minutos). Si el límite
resulta sistemáticamente chico para el uso real, subir los números en
`api/main.py` (`LimiteIP("login", 30, 300)` / `LimiteIP("ocr", 20, 300)`) y
desplegar — no hay configuración en caliente para esto todavía.
**Reiniciar el servicio en Render también borra los contadores** (viven en
memoria): es una salida de emergencia válida si hace falta desbloquear ya.

**Qué IP se usa:** `CF-Connecting-IP` si llega (Cloudflare delante de Render;
donde no hay Cloudflare, como Northflank, poner `ARANDUKA_CONFIAR_CF=0` porque
el cliente lo puede inventar), si no la de `ARANDUKA_PROXY_SALTOS` (n-ésima de
`X-Forwarded-For` desde la derecha), y si no la de la conexión. Nunca la
primera de `X-Forwarded-For` (falsificable).

**Usuario bloqueado por contraseñas malas:** el bloqueo es por usuario **y por
IP** (8 fallos en 15 min desde la misma IP), así un tercero no puede dejar
afuera a alguien desde otra IP. Además hay un tope de 50 fallos por usuario
sumando todas las IPs. Se libera solo a los 15 minutos o con un login correcto. Para ver
qué llega de verdad en producción: abrir `/estudio/diagnostico-ip` como ADMIN.
Si `ip_usada` sale igual para todos los usuarios, los límites se comparten:
ajustar `ARANDUKA_PROXY_SALTOS` en Render.

## "Atención: … no corre desde hace N horas" (cartel del ADMIN)

El backup diario (`backup.yml`, que además restaura la copia en una base de
prueba y revisa que traiga datos) y los recordatorios (`avisos.yml`) avisan a
la app al terminar bien (`POST /cron/latido/<trabajo>`). Si pasan más de 36 h
sin aviso, el ADMIN ve el cartel y sale un correo por día a los destinatarios
de los recordatorios. Revisar la pestaña **Actions** del repo: una corrida en
rojo (ver el paso que falló) o directamente sin corridas (Actions frenado por
facturación o cuenta, como el 29-30/09/2026). Requiere el secret
`ARANDUKA_CRON_TOKEN` en el repo (el mismo valor que en Render).
`GET /salud` (sin login) responde 503 si la base no contesta; Render sigue
usando `/version` a propósito para no despertar a Neon cada pocos segundos.

## Se rompió el balance / la auditoría no cierra

1. `GET /reportes/balance-comprobacion` (o `reportes.balance_comprobacion`
   desde Python) — si `cuadra` es `false`, hay un asiento descuadrado.
   Esto **no debería poder pasar nunca** por el patrón transaccional descrito
   en ARCHITECTURE.md §5 (y lo verifica `tests/test_propiedades.py`); si
   pasó, es una regresión seria — priorizar encontrar qué operación lo causó
   antes que cualquier otra cosa.
2. `seguridad.verificar_auditoria(con)` — si `integra` es `false`, alguien
   (o algo) modificó la tabla `auditoria` por fuera de la aplicación
   (`fila_alterada` da el id exacto). Esto es evidencia de acceso directo a
   la base fuera de la app — investigar quién tiene esas credenciales.
3. **No "arreglar" pisando datos a mano.** Restaurar desde el backup más
   reciente conocido-bueno (ver abajo) y recién ahí investigar la causa
   sobre una copia, nunca sobre la base viva.

## Restaurar un backup

Ver `docs/respaldo.md` para el procedimiento completo (`pg_restore`,
artefactos de GitHub Actions de 90 días). Resumen:

1. GitHub → Actions → **"Copia de seguridad de la base"** → la corrida del
   día que hace falta → descargar el artefacto.
2. **Restaurar primero a una base de prueba** (`restore_test`), nunca
   directo encima de la de producción, para confirmar que el dump sirve.
3. Recién con eso confirmado, restaurar sobre la base real si hace falta
   (`pg_restore --clean --if-exists`).
4. Neon también tiene point-in-time restore (~24 h) desde su propio panel,
   más rápido para un error reciente y chico.

## Rotar una API key / secret

| Secret | Dónde vive | Cómo rotarlo |
|---|---|---|
| `ARANDUKA_GEMINI_API_KEY` | Env var de Render | Generar una nueva en Google AI Studio, pegarla en Render (Environment), redeploy manual o esperar el próximo push |
| `ARANDUKA_OCR_API_KEY` (Anthropic) | Env var de Render | Panel de Anthropic → nueva key → Render Environment |
| `RENDER_DEPLOY_HOOK` | Secret del repo de GitHub | Render → Settings → Deploy Hook → regenerar → actualizar el secret en GitHub (Settings → Secrets → Actions) |
| `DATABASE_URL` (Neon) | Env var de Render + secret del repo (para `backup.yml`) | Panel de Neon → reset password → actualizar en **los dos** lugares (si se actualiza uno y no el otro, el backup diario empieza a fallar en silencio — revisar `gh run list -w "Copia de seguridad de la base"` después) |
| `ARANDUKA_CRON_TOKEN` | Env var de Render + secret/var del repo | Regenerar un token random, actualizar en Render y en el workflow que llama `/cron/avisos` |
| `ARANDUKA_FE_CERT_P12` + `ARANDUKA_FE_CERT_PASS` (certificado de firma de la factura electrónica) | Env vars del servicio (el .p12 en base64) | Al renovar el certificado: `base64 -w0 nuevo.p12` → pegar en `ARANDUKA_FE_CERT_P12`, actualizar la contraseña, redeploy. La pantalla Factura electrónica muestra titular y vencimiento. Sin estas variables la transmisión vuelve a ser simulada. |

Ninguna contraseña de usuario del sistema (login del estudio) vive en un
secret — esas están hasheadas (PBKDF2) en la base, se resetean con
`seguridad.cambiar_clave` / `PUT /usuarios/{id}/clave`.

## Facturas electrónicas "sin enviar a la SET"

**Qué es:** al facturar, la SET no respondió (sin red, timeout, SIFEN caído). La
venta se grabó igual y el DE quedó FIRMADO y marcado pendiente, con su firma.

**Qué pasa solo:** `.github/workflows/sifen.yml` llama cada 6 h a `POST /cron/sifen`,
que reintenta los pendientes de todas las empresas. Antes de reenviar uno se
consulta su CDC en la SET (`siConsDE`): si el primer envío había llegado, se lo
marca APROBADO sin reenviarlo (reenviarlo daría "CDC duplicado").

**A mano:** pantalla Factura electrónica → «Reenviar pendientes», o «Consultar en
la SET» en un DE firmado o rechazado.

**Ojo:** la SET da 72 h desde la firma para transmitir. Si un DE sigue pendiente
más de eso, revisar la conexión con SIFEN (certificado vencido, ambiente
test/producción equivocado) y, si la SET lo rechaza por extemporáneo, inutilizar
ese número. Sin certificado cargado no se reintenta nada (el modo simulado los
"aprobaría" sin que la SET los tenga).

## Decisiones pendientes del dueño del sistema

Estas cuatro cosas no las puede resolver un cambio de código — son cuentas o
plata de terceros, así que quedan anotadas acá hasta que se decidan:

| Pendiente | Por qué importa | Próximo paso concreto |
|---|---|---|
| **Monitoreo de errores (Sentry o similar)** | Hoy el único diagnóstico de un error en producción es leer los logs de Render a mano (ver "El sitio no responde" más arriba) — no hay alerta ni agregación de excepciones. | Crear una cuenta gratis en sentry.io, un proyecto Python. Con el DSN que da, avisar — la integración (`sentry-sdk`, unas líneas en `api/main.py`) es un cambio de código chico que se hace después. |
| **Render Starter (~US$7/mes)** | El plan free duerme el servicio tras ~15 min sin tráfico (mitigado a medias por `keepalive.yml`) y tiene menos CPU/memoria — la primera visita del día puede tardar. | Panel de Render → el servicio `aranduka-app` → Settings → cambiar de plan. Requiere que ya tengas un método de pago cargado ahí; no es algo que yo pueda tocar. |
| **Backup cifrado fuera de GitHub/Neon** | Hoy las dos copias que hay (Neon point-in-time ~24h, `backup.yml` diario a un artefacto de GitHub) viven dentro del mismo par de proveedores — un problema serio con la cuenta de GitHub o de Neon podría afectar a las dos a la vez. | Elegir un tercer lugar independiente (Backblaze B2 tiene una capa gratis de 10 GB, o alcanza con una carpeta cifrada en tu Google Drive/Dropbox personal). Una vez elegido, puedo escribir el paso de cifrado + subida como parte de `backup.yml` — solo hace falta la cuenta y las credenciales como secret del repo. |
| **Segunda vía de OCR (2ª key de Gemini o crédito en Anthropic)** | Gemini es gratis pero comparte cuota; Anthropic es el respaldo pero hoy está sin saldo (ver `docs/aranduka-facturas` / RUNBOOK "Gemini está lento"). Si Gemini tiene un problema serio, el sistema cae a Tesseract (sin IA) hasta que se resuelva. | O pedís aumento de cuota / una key nueva en Google AI Studio, o cargás saldo en la consola de Anthropic (console.anthropic.com → Billing). Cualquiera de las dos alcanza; no hace falta las dos. |

Ninguna de estas cuatro bloquea el uso normal del sistema hoy — son mejoras
de resiliencia, no hay nada roto mientras tanto.

## Contactos / accesos que hacen falta para operar esto

Ver `docs/entrega.md` y `docs/neon.md` para el detalle de cada panel. En
resumen, para atender un incidente hace falta acceso a: el panel de Render,
el panel de Neon, el repo de GitHub (para ver Actions y secrets), y las
consolas de Google AI Studio / Anthropic si el incidente es de OCR.
