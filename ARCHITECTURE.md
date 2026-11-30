# Arquitectura de Aranduka

Este documento explica **cómo está armado** el sistema — el "por qué" detrás
del código. Para saber **qué hace cada módulo** (funciones, ejemplos de uso),
ver el [README](README.md); para instalar/desplegar, `docs/despliegue.md`;
para incidentes en producción, [RUNBOOK.md](RUNBOOK.md).

## 1. Panorama general

```
Navegador (web/index.html, SPA sin build)
        │  fetch() + Authorization: Bearer <token> + X-Empresa: <slug>
        ▼
FastAPI (api/main.py)  ── un solo proceso uvicorn, sin workers ──
        │  middleware guardia_seguridad → resuelve empresa + usuario del token
        │  Depends(Perm("permiso"))    → autoriza por rol, ruta por ruta
        │  Depends(LimiteIP(...))      → limita por IP (login, OCR)
        ▼
contabilidad/*.py  (núcleo: partida doble, cartera, nómina, OCR, seguridad...)
        │  con.execute("... ?", params)   — SIEMPRE sintaxis SQLite
        ▼
contabilidad/db.py  — traductor SQLite → PostgreSQL al vuelo (ver §3)
        ▼
   ┌─────────────┴─────────────┐
   │                           │
SQLite (data/*.db)      PostgreSQL (Neon, producción)
 desarrollo/PC sola      una base por empresa cliente + una de control
```

Todo el negocio (`contabilidad/`) es Python puro con la única dependencia de
`sqlite3` de la librería estándar; `api/` es la capa HTTP; `web/index.html` es
la única pantalla que ve el usuario (SPA de un archivo, sin paso de build, sin
framework de frontend). El [README](README.md) tiene el detalle módulo por
módulo — acá solo lo que no se ve mirando un archivo suelto.

## 2. Multiempresa: una base de datos por cliente

Aranduka no es "una empresa, una instalación": es **un estudio contable con
varios clientes**, y cada cliente tiene su **propia base de datos aislada**
(no hay una tabla `empresa_id` compartida — es aislamiento físico, no
lógico). Detalle funcional en `docs/multiempresa.md`; acá el mecanismo:

- **Base de control** (`neondb` en Neon / `data/contabilidad.db` en SQLite
  mono-base): tabla `usuario` (login del estudio, único para todos los
  clientes), `empresa` (directorio: slug, RUC, nombre), `empresa_usuario`
  (qué contador ve qué cliente), `sesion`, `auditoria` de nivel estudio.
- **Base de cada empresa** (`<base>_e_<slug>` en PostgreSQL, o
  `data/empresas/<slug>.db` en SQLite): el libro contable completo de ese
  cliente — asientos, cartera, inventario, nómina, facturas, todo.
- El **request** elige la empresa con la cabecera `X-Empresa: <slug>`; el
  middleware la valida contra el directorio y las rutas del "plano de
  control" (`/auth`, `/empresas`, `/config`, `/usuarios`, `/estudio`,
  `/honorarios`, `/roles`, `/version`) usan siempre la base de control,
  ignorando esa cabecera. `api/main.py`: `db()` conecta a la empresa activa
  (o rebota 400 si no se eligió ninguna y ya hay empresas cargadas);
  `db_control()` conecta siempre a la de control.
- Un usuario **ve solo los clientes que tiene asignados** (tabla
  `empresa_usuario`); el rol `ADMIN` ve todos. Ver `contabilidad/empresas.py`.

**Por qué así y no con una columna `empresa_id`:** aísla por completo los
datos de un cliente de otro (un bug de filtrado nunca puede filtrar datos
entre clientes, porque físicamente están en bases distintas) y permite migrar,
respaldar o restaurar un solo cliente sin tocar a los demás.

## 3. El traductor SQLite → PostgreSQL (`contabilidad/db.py`)

Esta es la pieza menos obvia del código y la que más fácil se rompe si no se
entiende: **todo el núcleo (`contabilidad/*.py`) está escrito contra la
sintaxis de SQLite** (`con.execute("... ?", params)`, `cur.lastrowid`,
`datetime('now')`, `INSERT OR IGNORE`, `julianday(...)`) — nunca contra SQL
estándar ni contra PostgreSQL directamente.

Cuando `DATABASE_URL` está seteada, `db.py` envuelve la conexión de
`psycopg` en un objeto que **reescribe cada sentencia al vuelo** (`_traducir`
en `db.py`) antes de ejecutarla:

| Se escribe (SQLite) | Se ejecuta (PostgreSQL) |
|---|---|
| `?` como marcador de parámetro | `%s` |
| `datetime('now')` | `to_char((now() at time zone 'UTC'), ...)` |
| `INSERT OR IGNORE` | `INSERT ... ON CONFLICT DO NOTHING` |
| `CAST(julianday(a)-julianday(b) AS INTEGER)` | `(a)::date - (b)::date` |
| `cur.lastrowid` tras un INSERT | se le agrega `RETURNING id` al INSERT y se captura |
| `sqlite3.IntegrityError` | excepciones de `psycopg` reetiquetadas para que el mismo `except` las capture |

**Consecuencia práctica:** si escribís SQL nuevo en cualquier módulo de
`contabilidad/`, tiene que seguir usando la sintaxis SQLite de arriba — el
traductor no entiende SQL arbitrario, solo estos patrones puntuales. **Casi
todo el juego de pruebas corre contra los dos motores** — el job `test` de CI
hace `pytest` dos veces, una en SQLite y otra con un servicio PostgreSQL
(`ARANDUKA_TEST_PG=1`), y las fixtures compartidas (`con`, `control` en
`tests/conftest.py`) se adaptan: en Postgres cada test hace `DROP SCHEMA
public CASCADE` y, para los tests multiempresa, crea y borra las bases
`<base>_e_<slug>` reales. Esto importa porque el traductor es manual, no una
capa como SQLAlchemy: un cambio de esquema o una consulta nueva pueden andar
en SQLite y romperse solo en Postgres (pasó dos veces en 2026-09 —
`SUBSTR(x,-7)` y `LIKE` case-sensitive). Si agregás un archivo de tests con
su propia fixture, hacela consciente de `ARANDUKA_TEST_PG` o el leg de
Postgres corre en SQLite en silencio y CI miente sobre la cobertura.

**Migraciones incrementales:** `db._MIGRACIONES` es una lista de
`(tabla, columna, tipo)`; `inicializar()` la corre en cada arranque y agrega
las columnas que falten con `ALTER TABLE ... ADD COLUMN` (idempotente — si ya
existe, se ignora el error). Así una base de producción vieja se pone al día
sola con el próximo deploy, sin migraciones numeradas ni herramienta aparte.
Agregar una columna nueva = agregarla a `esquema.sql` (bases nuevas) **y**
a `_MIGRACIONES` (bases existentes) — quedarse en una sola rompe alguno de
los dos casos.

## 4. Autenticación, permisos y auditoría

- **Sesión**: `POST /auth/login` (usuario + contraseña + `codigo_totp` si el
  usuario activó MFA) devuelve un token opaco (`secrets.token_urlsafe(32)`),
  guardado en la tabla `sesion` con expiración de 8 h. Bloqueo por fuerza
  bruta **por usuario** (8 intentos / 15 min, contado en `auditoria`) y por
  **IP** (`LimiteIP`, ver `contabilidad/ratelimit.py`) — dos capas
  independientes, la de IP frena a quien prueba muchos usuarios distintos
  desde la misma máquina, cosa que el bloqueo por usuario no ve.
- **Autorización por ruta**: cada endpoint declara su permiso con
  `dependencies=[Perm("recurso.accion")]` (`api/main.py`). `Perm()` valida el
  nombre del permiso contra `seguridad.ROLES` al definirse (typo → la app no
  arranca) y en cada request compara el rol del token contra ese permiso.
  `_verificar_permisos_de_rutas()` corre al importar el módulo: si una ruta
  no está en `_ABIERTAS` y no tiene `Perm`, **la app no levanta** — falla
  cerrado en vez de dejar un endpoint sin control por descuido.
- **Auditoría a prueba de manipulación**: cada operación relevante inserta
  una fila en `auditoria` encadenada por hash SHA-256 del registro anterior
  (`seguridad.verificar_auditoria` detecta cualquier UPDATE/DELETE hecho por
  fuera de la aplicación, directo en la base).
- **MFA (TOTP)**: opcional, por usuario (`usuario.totp_secret/totp_activo`).
  `seguridad.mfa_generar_secreto/mfa_confirmar/mfa_desactivar`; endpoints
  `/auth/mfa/*` y `PUT /usuarios/{id}/mfa` (recuperación por un ADMIN). Ver
  `contabilidad/seguridad.py` y RUNBOOK.md §"Un usuario perdió su dispositivo
  de MFA".

## 5. Integridad transaccional

Cada operación de negocio que toca **más de una tabla con efecto contable**
(alta de factura = asiento + documento de cartera + a veces un cobro
automático) sigue el mismo patrón en todo el código:

- Los helpers de bajo nivel (`asientos.registrar`, `cartera.aplicar`,
  `facturas.eliminar`, etc.) reciben `commit: bool = True`.
- La función de negocio que orquesta varios pasos los llama con
  `commit=False`, hace **un solo `con.commit()` al final**, y
  `con.rollback()` ante cualquier excepción.

Antes de este patrón (endurecido a lo largo de 2026-09), un fallo a mitad de
una operación de varios pasos dejaba un asiento huérfano o una factura
borrada sin la nueva puesta en su lugar. `tests/test_propiedades.py` es la
red de seguridad de este invariante: fuzzing determinista (semilla fija, sin
Hypothesis) de cientos de operaciones contables al azar, verificando después
de **cada una** que el balance de comprobación cuadra y la cadena de
auditoría es íntegra — no una prueba puntual de un caso, sino la propiedad en
sí misma.

## 6. OCR de facturas por foto

`contabilidad/ocr.py` es la única vía para leer facturas manuscritas o de
talonario. Cascada de proveedores, cada uno reemplazable/desactivable por
configuración:

1. **Gemini** (`gemini-flash-lite-latest`, escala a `gemini-flash-latest` si
   la confianza es baja) — primario, gratis dentro de la cuota del proyecto
   Google Cloud del estudio.
   Además de Gemini, las IA gratis compatibles con OpenAI (Groq, OpenRouter,
   Mistral; `_LIBRES_CATALOGO`) con clave en el entorno. Cada proveedor acepta
   varias claves (por turno) y un modelo que da 429 queda en espera y se
   saltea. Con `ocr_consenso=dudosa` (por defecto) lee UNA y solo si la
   lectura sale dudosa opinan 2 más en paralelo y `_combinar()` vota: así cada
   foto gasta cupo de una sola IA y los cupos se suman. `siempre` = todas leen
   cada foto.
2. **Anthropic** (modelo de visión) — respaldo pago si las gratis fallan o
   quedan con confianza < 0.5.
3. **Tesseract/pypdf** (OCR clásico) — último recurso, sin IA.

Reglas de diseño que costó descubrir y que **no hay que deshacer**:
- El modelo devuelve **todos los importes como texto exacto** de la factura,
  nunca ya calculados — el parser (`_num()`, que entiende `.`/`,` como
  separador de miles a la paraguaya) hace la conversión. Dejar que el modelo
  "haga la cuenta" fue la causa de varios misreads reales en producción.
  No se le pide "sumá A + B": se le pide "copiá el texto que ves".
- `_normalizar_vision()` reconcilia tres fuentes del total (declarado,
  desglose IVA, suma de ítems): si coinciden o hay una explicación limpia
  (un cero de más/menos), corrige; **si genuinamente se contradicen, no
  adivina** — marca `monto_dudoso=True` y tapa la confianza a ≤0.4 en vez de
  forzar un número con falsa confianza (para que el modelo grande reintente
  o lo revise una persona).
- Sin realce de imagen (autocontrast/unsharp): probado y descartado — hacía
  que el modelo confundiera el separador de miles con el decimal.
- Rate-limit dedicado (`LimiteIP("ocr", ...)`) porque cada llamada gasta
  cuota/plata de un proveedor externo — a diferencia del resto de la API,
  el costo de un abuso acá no es solo de cómputo propio.

## 7. Frontend

`web/index.html` es una SPA de un archivo sin build ni framework — funciones
puras extraídas a `web/aranduka.js` (UMD: `window.Aranduka`/`A` en el
navegador, `require()` en Node para los tests) y el resto del render vive
inline en el HTML. `api()`/`apiJson()` centralizan el `fetch` a la API salvo
donde la respuesta necesita inspeccionarse antes de decidir (p. ej. el login
con MFA lee `mfa_requerido` del cuerpo de un 401, algo que `api()` no expone
porque trata todo 401 como sesión expirada).

## 8. CI/CD

```
push a main
   │
   ▼
GitHub Actions "CI"  (.github/workflows/ci.yml)
   ├─ test    → pytest, dos veces: SQLite y PostgreSQL (servicio en el runner)
   ├─ front   → node --test web/*.test.js (funciones puras del front)
   ├─ e2e     → Playwright, un flujo de humo completo end-to-end
   └─ docker  → build de la imagen + smoke test
   │  (los 4 tienen que pasar)
   ▼
"Construir y publicar imagen"  (deploy.yml, workflow_run: solo si CI ⇒ success)
   ├─ build + push a ghcr.io/carlosprieto15041996-spec/aranduka:latest
   └─ POST al Deploy Hook de Render (secret RENDER_DEPLOY_HOOK)
   │
   ▼
Render baja la imagen nueva y reinicia el servicio (aranduka-app, plan free)
```

Puntos que no son obvios mirando un workflow suelto:
- Render **no** hace autodeploy por git (`autoDeploy: false` en
  `render.yaml`) — despliega la **imagen** que publica `deploy.yml`, no el
  repo. Así un commit con tests rojos nunca llega a producción, y un
  problema de conexión GitHub↔Render no bloquea el pipeline.
- `keepalive.yml` pinguea `/version` cada 10 min porque el plan free de
  Render duerme el servicio tras ~15 min sin tráfico — sin esto, la primera
  visita del día tarda ~30-60 s en "despertar".
- `backup.yml` hace `pg_dump` diario de **todas** las bases (control + una
  por cliente) a un artefacto de GitHub (90 días) — independiente del
  point-in-time restore de Neon (~24 h). Detalle en `docs/respaldo.md`.
- Un solo proceso `uvicorn`, sin `--workers`: por eso el rate-limit por IP
  (`contabilidad/ratelimit.py`) puede vivir en un diccionario en memoria del
  proceso — si algún día se escala a más de una instancia, ese diccionario
  deja de ser compartido y hace falta un backend centralizado (Redis).

## 9. Decisiones tomadas y su porqué (para no revertirlas sin querer)

| Decisión | Alternativa descartada | Por qué |
|---|---|---|
| Traductor SQL manual (§3) | SQLAlchemy Core/ORM | Migrar ahora es una reescritura grande de bajo valor inmediato; se prefirió endurecer la cobertura de pruebas contra los dos motores. Ver `docs/despliegue.md` §5 y el histórico de la revisión externa de arquitectura (2026-09) que lo evaluó y lo pospuso. |
| Fuzzing con `random` + semilla fija (`test_propiedades.py`) | Instalar Hypothesis | Cero dependencias nuevas para una necesidad puntual (probar el invariante contable bajo secuencias variadas), con el mismo resultado práctico. |
| Rate-limit en memoria del proceso | Redis / `slowapi` | El servicio corre en una sola instancia sin workers (Render free/starter) — no hace falta estado compartido todavía; documentado como el punto a revisar si se escala. |
| QR de MFA con `segno` (ya usado para el KuDE de SIFEN) | Una librería de QR nueva | Reutilizar una dependencia ya presente en vez de sumar otra para lo mismo. |
| SPA de un archivo sin build | React/Vue + bundler | El equipo es de una persona y el sistema es de uso interno de un estudio contable, no un producto con equipo de frontend — un paso de build es costo sin beneficio claro hoy. Se está extrayendo lógica pura a `web/aranduka.js` como paso intermedio, sin comprometerse a un framework. |
| Aislamiento multiempresa por base de datos física (§2) | Columna `empresa_id` compartida | Un bug de filtrado no puede filtrar datos entre clientes de un estudio contable — el costo es una base más por cliente, aceptable a esta escala. |
| Fotos/PDF de facturas en la tabla `adjunto` de la base de cada empresa (`contabilidad/adjuntos.py`) | Disco del contenedor (`data/facturas/`) | El disco de Render se borra en cada deploy y no entra al backup; además era común a todas las empresas. En la base se respaldan con `backup.yml` y quedan aisladas por cliente. Costo: ocupan lugar en Neon (se guardan achicadas a 2400 px, ~300-600 KB por foto). |
| CSP sin `'unsafe-inline'` para scripts: solo el `<script>` de `index.html`, autorizado por su hash (`api/main.py:_csp`) | Escapar a mano cada `${}` de la SPA | Son cientos de interpolaciones; con un solo descuido un nombre de proveedor podía robar la sesión de un ADMIN. Con la CSP, aunque se cuele HTML, no ejecuta código. Por eso **no se usan `onclick=""` en el HTML**: los botones llevan `data-xlsx` / `data-tok` / `data-dl` / `data-fn` y un único listener. |

## 10. Deuda técnica conocida (no es "no se sabe", es "se decidió no ahora")

- Firma digital XAdES-BES + transmisión real a la SET (SIFEN): bloqueado en
  que el cliente consiga su certificado digital — no hay código pendiente,
  hay un trámite externo pendiente. Ver `contabilidad/facturacion_electronica.py`.
- Validación de los formatos Hechauka F211/F221 y el archivo de Marangatú
  contra casos reales aceptados por la DNIT: necesita que un contador
  matriculado los revise contra presentaciones reales, no es verificable
  solo con pruebas automatizadas.
- Ver también RUNBOOK.md §"Decisiones pendientes del dueño del sistema"
  (Sentry, Render Starter, backup cifrado fuera de GitHub, 2ª vía de OCR).
