"""Arranque de Aranduka en una PC local: SQLite, sin Docker.

Lo usan  arrancar.bat / apagar.bat / actualizar.bat.  Directo:

    python -m scripts.local arrancar
    python -m scripts.local apagar
    python -m scripts.local actualizar

Toda la lógica está acá (no en los .bat) porque Python es más confiable que
el batch de Windows. Solo usa la librería estándar: se puede correr con el
Python del sistema antes de que exista el entorno.

Por defecto escucha en 127.0.0.1:8000 (solo esta PC). Para varias PCs del
estudio:  set ARANDUKA_HOST=0.0.0.0  y activá el login desde "Usuarios y accesos".
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
VENV = RAIZ / ".venv"
PIDFILE = RAIZ / "data" / ".servidor.pid"


def _cargar_env() -> None:
    """Lee un `.env` de la carpeta del proyecto (CLAVE=valor por línea, `#` para
    comentarios). Una variable de entorno real tiene prioridad. Mismo formato que
    el que lee el servidor en scripts/local_run.py."""
    f = RAIZ / ".env"
    if not f.exists():
        return
    # utf-8-sig: tolera el BOM que agregan el Bloc de notas y PowerShell.
    for linea in f.read_text(encoding="utf-8-sig").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            k, _, v = linea.partition("=")
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_cargar_env()
PORT = int(os.environ.get("ARANDUKA_PORT", "8000"))
HOST = os.environ.get("ARANDUKA_HOST", "127.0.0.1")
_WIN = os.name == "nt"
VENV_PY = VENV / ("Scripts" if _WIN else "bin") / ("python.exe" if _WIN else "python")
URL = f"http://localhost:{PORT}/ui/"


def _puerto_ocupado() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def _responde() -> bool:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/version", timeout=3)
        return True
    except Exception:
        return False


def _asegurar_venv() -> None:
    if VENV_PY.exists():
        return
    print("  Preparando el entorno por primera vez.")
    print("  Tarda unos minutos y necesita internet una sola vez...\n")
    subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
    subprocess.run([str(VENV_PY), "-m", "pip", "install", "--upgrade", "pip", "-q"], check=True)
    subprocess.run([str(VENV_PY), "-m", "pip", "install", "-e", "."], check=True, cwd=RAIZ)
    print("\n  Entorno listo.\n")


def _matar_servidor() -> bool:
    matado = False
    try:
        pid = int(PIDFILE.read_text(encoding="utf-8").strip())
        if _WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True)
        else:
            os.kill(pid, 15)
        matado = True
    except Exception:
        pass
    PIDFILE.unlink(missing_ok=True)
    if _WIN:  # respaldo: por el puerto
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
        for linea in out.splitlines():
            if f":{PORT} " in linea and "LISTENING" in linea:
                subprocess.run(["taskkill", "/F", "/PID", linea.split()[-1]],
                               capture_output=True)
                matado = True
    return matado


def arrancar() -> int:
    if _responde():
        print("  Aranduka ya estaba corriendo.")
        webbrowser.open(URL)
        return 0
    if _puerto_ocupado():
        print(f"  [ERROR] El puerto {PORT} esta ocupado por otro programa (Docker Desktop?).")
        print("  Cerralo y volve a intentar.")
        print("  Si usabas Aranduka con Docker antes:  docker compose down")
        return 1

    _asegurar_venv()

    print("  Arrancando el servidor...")
    kwargs = {"cwd": str(RAIZ)}
    if _WIN:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 7  # SW_SHOWMINNOACTIVE
        kwargs["startupinfo"] = si
        kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
    subprocess.Popen([str(VENV_PY), "-m", "scripts.local_run"], **kwargs)

    for _ in range(45):
        if _responde():
            print(f"\n  LISTO.  Aranduka esta corriendo:\n      {URL}")
            if HOST != "127.0.0.1":
                ip = socket.gethostbyname(socket.gethostname())
                print(f"  Desde otra PC del estudio:\n      http://{ip}:{PORT}/ui/")
            print("\n  Para APAGARLO: doble clic en apagar.bat")
            webbrowser.open(URL)
            return 0
        time.sleep(1)
    print(f"\n  Esta tardando mas de lo normal. Proba abrir  {URL}  a mano.")
    return 0


def _copia_de_seguridad() -> None:
    """Copia comprimida y verificada de la base, con el venv. Silenciosa si algo
    falla (no queremos que un backup roto trabe el apagado)."""
    db_env = os.environ.get("CONTABILIDAD_DB")
    db = Path(db_env) if db_env else RAIZ / "data" / "contabilidad.db"
    if not VENV_PY.exists() or not db.exists():
        return
    try:
        r = subprocess.run([str(VENV_PY), "-m", "scripts.backup_programado"],
                           cwd=str(RAIZ), capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            print("  Copia de seguridad guardada en  data" + os.sep + "backups" + os.sep)
    except Exception:
        pass


def apagar() -> int:
    corriendo = _puerto_ocupado() or PIDFILE.exists()
    matado = _matar_servidor()
    if matado or corriendo:
        _copia_de_seguridad()
        print("  Aranduka apagado. Los datos quedan en  data" + os.sep + "contabilidad.db")
    else:
        print("  Aranduka no estaba corriendo.")
    return 0


def actualizar() -> int:
    if not (RAIZ / ".git").exists():
        print("  [ERROR] Esta carpeta no es un clon de Git, asi que no se puede")
        print("  actualizar sola. Opciones:")
        print("    - Volve a bajar la ultima version con:  git clone <url> ...")
        print("    - O pedile a quien te paso Aranduka la carpeta nueva.")
        return 1
    apagar()
    print("\n  Bajando la ultima version...")
    if subprocess.run(["git", "pull"], cwd=str(RAIZ)).returncode != 0:
        print("  [ERROR] No se pudo actualizar (revisa git / internet).")
        return 1
    if not VENV_PY.exists():
        subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
    subprocess.run([str(VENV_PY), "-m", "pip", "install", "-e", "."], cwd=str(RAIZ))
    print("\n  Listo. Volve a abrir  arrancar.bat")
    return 0


_CMDS = {"arrancar": arrancar, "apagar": apagar, "actualizar": actualizar}


def main() -> int:
    cmd = sys.argv[1].lower() if len(sys.argv) > 1 else "arrancar"
    fn = _CMDS.get(cmd)
    if fn is None:
        print(f"uso: python -m scripts.local [{' | '.join(_CMDS)}]")
        return 2
    return fn()


if __name__ == "__main__":
    raise SystemExit(main())
