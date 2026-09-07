# Aranduka en una computadora del estudio

Correr Aranduka en una PC, con su propia base de datos, **sin Docker y sin
depender de internet** (salvo la primera instalación).

## Una sola vez

1. **Instalar Python** — <https://www.python.org/downloads/>
   En el instalador, **tildá "Add python.exe to PATH"** antes de *Install Now*.
2. **Copiar la carpeta del proyecto** a la PC (o clonarla con Git si vas a usar
   `actualizar.bat`).
3. Doble clic en **`arrancar.bat`**. La primera vez arma el entorno y baja los
   componentes — tarda ~2 minutos y necesita internet **una sola vez**. Cuando
   termina, abre el navegador solo.

De ahí en más ya no hace falta internet para usarlo.

## Uso diario

| Acción | Archivo (doble clic) |
|---|---|
| Arrancar | `arrancar.bat` — abre el navegador en `http://localhost:8000/ui/` |
| Apagar | `apagar.bat` |
| Actualizar a la última versión | `actualizar.bat` (necesita Git + internet) |

- Los datos viven en **`data\contabilidad.db`** (un solo archivo).
- El servidor corre en una ventana minimizada llamada *"Aranduka (no cerrar…)"*.
  Cerrar esa ventana también lo apaga.

## Copias de seguridad

El archivo `data\contabilidad.db` **es** toda tu contabilidad — copialo a un
pendrive o a la nube cada tanto.

Para una copia automática comprimida y verificada (conserva las 30 últimas en
`data\backups\`), programá esto una vez en el **Programador de tareas de
Windows** (diario, 23:00):

- Programa: `pythonw`
- Argumentos: `-m scripts.backup_programado`
- Iniciar en: la carpeta del proyecto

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
- **Querés empezar de cero** → borrá la carpeta `.venv` (se rehace sola en el
  próximo arranque). Para borrar los datos, borrá `data\contabilidad.db`.
