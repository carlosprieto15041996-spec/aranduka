# Respaldo y restauración

## Cómo se respalda hoy

- **Neon** (automático): el plan free guarda ~24 h de historial (point-in-time
  restore) desde el panel de Neon. Sirve para "deshacer" un error reciente.
- **Copia propia** (`.github/workflows/backup.yml`): todos los días a las 03:30 PY
  hace `pg_dump` de **todas** las bases (la de control + una por cliente) y sube
  el resultado como **artefacto de GitHub**, que se guarda **90 días**.
  - Se puede disparar a mano: pestaña **Actions → "Copia de seguridad de la base"
    → Run workflow**.
  - Requiere el secret del repo `DATABASE_URL` (ya configurado).

## Descargar una copia

1. GitHub → pestaña **Actions** → **"Copia de seguridad de la base"**.
2. Abrí la corrida del día que querés.
3. Sección **Artifacts** → descargá `aranduka-backup-AAAAMMDD-HHMM`.
4. Adentro hay un `.dump` por base:
   - `neondb.dump` — usuarios del estudio + directorio de empresas.
   - `neondb_e_<slug>.dump` — la contabilidad de cada cliente.

## Restaurar

Con el cliente de PostgreSQL 18 instalado (`pg_restore`):

```bash
# a una base NUEVA y vacía (recomendado: probar primero acá)
createdb -h <host> -U <user> restore_test
pg_restore --no-owner --no-privileges -d "postgresql://<user>:<pass>@<host>/restore_test" neondb.dump

# o encima de una base existente, reemplazando su contenido
pg_restore --clean --if-exists --no-owner --no-privileges \
  -d "postgresql://<user>:<pass>@<host>/neondb" neondb.dump
```

`--clean --if-exists` borra los objetos antes de recrearlos: **reemplaza** los
datos de esa base. Hacé una copia antes si hay dudas.

## Recomendación

La copia de GitHub cubre el caso grave (Neon se pierde, borrado accidental viejo).
Para tranquilidad extra, una vez por trimestre: descargá un artefacto y probá el
`pg_restore` a una base `restore_test` — si termina sin errores, el respaldo sirve.
