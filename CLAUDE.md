# Aranduka — guía rápida para Claude

Sistema contable multiempresa para estudios contables de Paraguay. Python 3.11+ · FastAPI · SQLite (local) / PostgreSQL (prod, Neon) · SPA vanilla JS sin build.
Detalle de diseño: `ARCHITECTURE.md` (leer la sección puntual, no entero). Incidentes: `RUNBOOK.md`. Qué hace cada módulo: `README.md`.

## Mapa
- `contabilidad/` — lógica de negocio, un módulo por dominio (`facturas.py`, `asientos.py`, `cartera.py`, `marangatu.py`, `vencimientos.py`, `nomina.py`…). `db.py` = conexión + traductor SQLite→PostgreSQL. `esquema.sql` = DDL. `plan_base.py` = plan de cuentas.
- `api/main.py` — TODAS las rutas (~3500 líneas). Buscar con Grep por la ruta (`"/facturas`), no leer entero.
- `web/index.html` — SPA (~3400 líneas; CSS L10-360, JS L366-fin). `web/aranduka.js` = funciones puras testeadas.
- `tests/` — pytest, un `test_<módulo>.py` por módulo. `e2e/` = Playwright.
- `scripts/` — `cli.py` (entry `aranduka`), `demo.py`, `local.py` (arranque local), `migrar_db.py`.

## Índice de la SPA (`web/index.html`) — Grep por nombre de función, no leer el archivo
Shell/nav: `renderShell`, `renderNav`, `TABS`, `renderLogin`, `renderSetup`, `renderWelcome`
Estudio: `pantallaEmpresas`, `pantallaEquipo`, `pantallaHonorarios`, `pantallaCalendario`, `pantallaCalendarioCliente`, `modalPresentacion`, `pantallaFeriados`, `pantallaColaOperativa`, `pantallaChecklist`, `pantallaConfigAvisos`, `panelAvisos`
Vistas: `viewDashboard`, `viewFacturas`, `viewDiario`, `viewMayor`, `viewCuentas`, `viewCartera`, `viewInventario`, `viewNomina`, `viewFE`, `viewIntegraciones`, `viewFiscal` (+ `renderIRE`, `renderIRP`, `renderDDJJ`, `renderAnticipos`, `renderImportaciones`), `viewAnalitica`, `viewMigracion`, `viewUsuarios`, `viewAuditoria`, `viewReportes`
Modales: `panelSeguridad` (MFA), `panelDocumento` (cobros/pagos)

## Comandos
- Tests: `.venv/Scripts/python -m pytest -q` (SQLite). Front: `node --test web/*.test.js`. E2E: `npm run test:e2e`.
- Tests contra Postgres: `ARANDUKA_TEST_PG=1 DATABASE_URL=... pytest` (contenedor descartable `postgres:16-alpine`; no tocar otros Postgres).
- Dev server: `.claude/launch.json` → `contable-web` (uvicorn :8010).
- Release: cambiar código → subir `VERSION` → commit → `git push` → CI → deploy automático a Render. Después: `gh run watch` hasta ver CI verde (el leg PostgreSQL atrapa cosas que SQLite no).

## Reglas (aprendidas con bugs reales — no revertir)
- **SQL portable por construcción**: nada de `SUBSTR(x,-n)`, `LIKE` sensible a mayúsculas (usar `UPPER(a) LIKE UPPER(?)`), `INSERT OR REPLACE`. No agregar más magia a `db._traducir()`.
- **Transacciones**: los helpers (`asientos.registrar`, `cartera.*`, `retenciones.*`) aceptan `commit=`; una operación de negocio los llama con `commit=False`, hace UN `con.commit()` al final y `rollback()` ante excepción. Ninguna función llamada con `commit=False` puede comitear por dentro.
- **Tests con fixture propia** deben respetar `ARANDUKA_TEST_PG`; si no, el leg Postgres corre en SQLite en silencio.
- `asientos.anular()` marca original Y reversión como `anulado=1` — es CORRECTO, no "arreglarlo".
- En PostgreSQL los ids (SEQUENCE) tienen huecos por rollbacks legítimos — no usarlos como detector de carreras.
- Cada ruta nueva declara `dependencies=[Perm("...")]` o la app no arranca.
- SPA: nada de `onclick=""` ni JS inline nuevo fuera del `<script>` principal: la CSP solo autoriza ese script por hash y bloquea el resto. Botones: `data-xlsx`/`data-tok`/`data-dl`/`data-fn` (listener único) o `.onclick=` desde JS.
- Liquidaciones de impuestos y estado de resultados de un año: `estado_resultados(..., sin_regularizacion=True)`; si no, un año ya regularizado da 0. El balance general NO lo usa (el resultado ya está en 1290).
- `.bat` deben ir en CRLF (Write escribe LF → convertir antes de commitear).
- Antes de "arreglar" un hallazgo de revisión, verificarlo uno mismo; reproducir el bug sin el fix (`git stash`) antes de dar el fix por bueno.
- Aranduka NO se conecta a la DNIT por API (no existe): genera archivos que el contador sube a Marangatú/Tesakã/REI/REOP.
- Reglas fiscales marcadas `dudoso=True` o "a confirmar con contador" no se dan por válidas sin confirmación.
