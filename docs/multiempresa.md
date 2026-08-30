# Multiempresa — un estudio, varios clientes

Aranduka está pensado para un **contador con varias empresas cliente**, no para una
sola empresa.

## Cómo funciona

- **Base de control**: la que nombran `DATABASE_URL` (PostgreSQL) o `CONTABILIDAD_DB`
  (SQLite). Guarda los **usuarios del estudio** y el **directorio de empresas**
  (tabla `empresa`).
- **Una base por cliente**: cada empresa tiene su propia base con todo el esquema
  contable, aislada del resto.
  - PostgreSQL: `<base>_e_<slug>` (se crea con `CREATE DATABASE`).
  - SQLite: `data/empresas/<slug>.db`.
- El navegador manda la cabecera **`X-Empresa: <slug>`** en cada petición. El
  middleware la valida contra el directorio y fija `EMPRESA_ACTUAL`; `db()`
  entrega la conexión a esa base. Los endpoints del directorio usan `db_control()`.

## Uso

1. El equipo del estudio inicia sesión una sola vez.
2. Pantalla **"Elegí una empresa"**: lista de clientes + formulario para crear uno
   nuevo (razón social + RUC → el sistema arma la base con el plan de cuentas y el
   ejercicio del año).
3. En la barra superior, el botón **🏢 &lt;empresa&gt;** vuelve a esa pantalla para
   cambiar de cliente.

## API

| Método | Ruta | Efecto |
|---|---|---|
| `GET` | `/empresas` | lista del directorio |
| `POST` | `/empresas` | `{nombre, ruc?, plan_base?}` → crea empresa + su base |
| `POST` | `/empresas/{slug}/archivar?activa=` | activa / archiva |
| `DELETE` | `/empresas/{slug}?confirmar=<slug>` | borra la empresa **y toda su base** |

## Migración de datos existentes

Si ya había una base con datos (antes de multiempresa), registrala como primera
empresa con `empresas.registrar_existente(con_control, slug, nombre, ruc)` — no
recrea la base, sólo la añade al directorio.
