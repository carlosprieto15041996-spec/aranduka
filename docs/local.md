# Aranduka en una computadora del estudio

Correr Aranduka en una PC, con su propia base de datos, **sin Docker**. Después
de la primera instalación funciona sin internet para lo esencial (contabilidad,
libros, cierre); solo dos cosas siguen necesitando conexión: el **autocompletado
de RUC por nombre** (consulta el padrón de la DNIT) y el **OCR de facturas por
foto** (ver más abajo).

## Una sola vez

1. **Instalar Python** — <https://www.python.org/downloads/>
   En el instalador, **tildá "Add python.exe to PATH"** antes de *Install Now*.
2. **Instalar Git** — <https://git-scm.com/download/win> — y bajar Aranduka con
   `git clone`. Es lo recomendado: así `actualizar.bat` funciona.
   (Si en cambio copiás la carpeta a mano, todo anda igual **menos**
   `actualizar.bat`: para actualizar vas a tener que reemplazar la carpeta.)
3. Doble clic en **`arrancar.bat`**. La primera vez arma el entorno y baja los
   componentes — tarda ~2 minutos y necesita internet **una sola vez**. Cuando
   termina, abre el navegador solo.
   - Windows puede mostrar un cartel del **Firewall** ("¿Permitir el acceso?").
     Aunque uses Aranduka en una sola PC, podés apretar *Cancelar* sin problema —
     el sistema igual funciona en `localhost`. Solo hace falta *Permitir* si vas
     a entrar desde otras computadoras del estudio (ver la sección de abajo).

## Uso diario

| Acción | Archivo (doble clic) |
|---|---|
| Arrancar | `arrancar.bat` — abre el navegador en `http://localhost:8000/ui/` |
| Apagar | `apagar.bat` |
| Actualizar a la última versión | `actualizar.bat` (solo si bajaste Aranduka con `git clone`; necesita internet) |

- Los datos viven en **`data\contabilidad.db`** (un solo archivo).
- El servidor corre en una ventana minimizada llamada *"Aranduka (no cerrar…)"*.
  Cerrar esa ventana también lo apaga.

## Copias de seguridad

**`apagar.bat` ya hace una copia automática** cada vez que apagás el servidor:
comprimida, verificada, en `data\backups\`, conserva las 30 últimas. No hay que
configurar nada.

Aparte de eso: el archivo `data\contabilidad.db` **es** toda tu contabilidad —
copialo a un pendrive o a la nube cada tanto, por si se rompe el disco.

Si querés además una copia diaria a hora fija (aunque no apagues el servidor),
programá esto una vez en el **Programador de tareas de Windows** (diario, 23:00):

- Programa: `.venv\Scripts\pythonw.exe`
- Argumentos: `-m scripts.backup_programado`
- Iniciar en: la carpeta del proyecto

## OCR de facturas por foto

La lectura de facturas por foto usa **Google Gemini** y necesita internet + una
clave gratuita:

1. Sacá la clave en <https://aistudio.google.com/app/apikey>.
2. Creá una variable de entorno de usuario `ARANDUKA_GEMINI_API_KEY` con ese
   valor (Panel de control → *Editar variables de entorno*), **o** poné un
   archivo `.env` en la carpeta del proyecto con la línea
   `ARANDUKA_GEMINI_API_KEY=...`.
3. Reiniciá con `apagar.bat` + `arrancar.bat`.

Sin la clave, la pestaña **Facturas** funciona igual pero solo con carga manual.

## Varias PCs del estudio contra esta

Por defecto Aranduka escucha **solo en esta PC** (no se ve desde la red). Para
que entren otras computadoras del estudio:

1. Antes de `arrancar.bat`, definí la variable `ARANDUKA_HOST=0.0.0.0`
   (Panel de control → *Editar variables de entorno* → nueva variable de
   usuario), o creá un `.bat` propio que haga `set ARANDUKA_HOST=0.0.0.0` y
   después llame a `arrancar.bat`.
2. **Activá el login**: entrá a *Usuarios y accesos* y creá el usuario
   administrador. Con varias PCs, dejar el sistema sin login expone toda la
   contabilidad a cualquiera en la red.
3. Permití el puerto 8000 en el Firewall de Windows la primera vez que lo pida.
4. Desde las otras PCs: `http://<ip-de-esta-pc>:8000/ui/` (la IP la muestra
   `arrancar.bat` cuando `ARANDUKA_HOST` no es 127.0.0.1).

## Si algo falla

- **"No se encuentra Python"** → instalalo y acordate de tildar *Add to PATH*.
- **"El puerto 8000 está ocupado"** → tenés otro programa usándolo (a veces
  Docker Desktop). Cerralo. Si antes usabas Aranduka con Docker, abrí una
  consola en la carpeta y escribí `docker compose down`.
- **La primera instalación falla** → suele ser la conexión. Volvé a abrir
  `arrancar.bat`; retoma desde donde quedó.
- **`actualizar.bat` dice "esta carpeta no es un clon de Git"** → bajaste
  Aranduka copiando la carpeta, no con `git clone`. Para actualizar: pedí la
  carpeta nueva, o volvé a bajarla con `git clone` (los datos son tu
  `data\contabilidad.db`, copialo antes y volvé a ponerlo después).
- **El OCR de facturas no lee nada** → falta la clave de Gemini o no hay
  internet (ver *OCR de facturas por foto* más arriba).
- **Querés empezar de cero** → borrá la carpeta `.venv` (se rehace sola en el
  próximo arranque). Para borrar los datos, borrá `data\contabilidad.db`.
