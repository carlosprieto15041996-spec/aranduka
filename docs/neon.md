# Migrar la base de datos a Neon (PostgreSQL gratis)

La base de datos gratuita de Render **caduca a los ~30 días**. Neon
(https://neon.tech) ofrece PostgreSQL con una capa gratuita permanente
(0,5 GB, sin tarjeta). La app no cambia: solo se apunta `DATABASE_URL` a Neon.

Hacelo **antes** de la fecha de caducidad que muestra Render.

---

## 1. Crear la base en Neon

1. Entrá a https://console.neon.tech y creá una cuenta (podés usar GitHub).
2. **Create project** → nombre `aranduka`, región la más cercana (São Paulo / US East).
3. En **Dashboard → Connection string** copiá la URL (empieza con
   `postgresql://…neon.tech/neondb?sslmode=require`). Esa es la nueva `DATABASE_URL`.

## 2. Copiar los datos de Render a Neon

### Opción A — con el asistente de Neon (sin instalar nada)

1. En Render → base `aranduka-db` → **Connect → External** → copiá la
   *External Database URL*.
2. En Neon → **Project → Settings → "Import data"** (o *Migrate*) → pegá esa URL
   de Render como origen → **Import**. Neon copia todo del lado del servidor.

### Opción B — con el script del proyecto (desde tu PC)

Necesitás `pip install "psycopg[binary]"` (ya viene si instalaste `.[postgres]`).

```bash
python -m scripts.migrar_db \
  --desde "postgresql://…externa-de-render…" \
  --hacia "postgresql://…neon.tech/neondb?sslmode=require"
```

Crea el esquema en Neon, copia todas las filas, repone las claves foráneas y los
contadores de id, y al final verifica que la cantidad de filas coincida.

## 3. Apuntar la app a Neon

En Render la base la maneja el *Blueprint* (`render.yaml`). Para desengancharla:

1. Editá `render.yaml` — reemplazá el bloque `envVars` del `DATABASE_URL` y borrá
   el bloque `databases:`:

   ```yaml
   services:
     - type: web
       name: aranduka
       runtime: docker
       plan: free
       healthCheckPath: /version
       autoDeploy: true
       envVars:
         - key: DATABASE_URL
           sync: false            # se define a mano en el panel de Render (URL de Neon)
         - key: ARANDUKA_SEGURIDAD_ACTIVA
           value: "1"
   # (sin bloque `databases:`)
   ```

2. `git commit -am "db en Neon" && git push`
3. En Render → servicio **aranduka** → **Environment** → editá `DATABASE_URL` y
   pegá la URL de Neon → **Save** (redespliega solo).
4. Render te va a ofrecer **borrar `aranduka-db`** (ya no está en el blueprint):
   confirmá **después** de comprobar que Neon anda.

## 4. Comprobar

- Abrí `https://aranduka-app.onrender.com/ui/` → entrá con tu usuario.
- `https://aranduka-app.onrender.com/config/publico` debe decir `"motor_bd": "postgresql"`.
- Los datos (asientos, facturas, usuarios) tienen que estar todos.

## 5. Copias de seguridad en Neon

Neon hace *point-in-time restore* automático en el plan gratis (7 días de
historial). Igual podés bajar una copia manual con `aranduka backup` si tenés
`pg_dump` instalado.
