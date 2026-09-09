"""El lanzador local (`scripts/local.py`) — lo que usan arrancar/apagar/actualizar.bat.

Invariante clave: `scripts.local` **solo puede importar de la librería estándar**,
porque corre con el Python del sistema ANTES de que exista el entorno `.venv`.
Si alguien mete un `import fastapi` (o cualquier dependencia) el arranque en una
PC nueva se rompe y nadie se entera hasta que el usuario abre arrancar.bat.
"""
import ast
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import local

_RUTA = Path(local.__file__)


def _imports_top_level(fuente: str) -> set[str]:
    """Solo los import a nivel de módulo (no los que están dentro de funciones)."""
    mods = set()
    for nodo in ast.parse(fuente).body:
        if isinstance(nodo, ast.Import):
            mods.update(a.name.split(".")[0] for a in nodo.names)
        elif isinstance(nodo, ast.ImportFrom) and nodo.level == 0 and nodo.module:
            mods.add(nodo.module.split(".")[0])
    return mods


def test_local_solo_importa_stdlib():
    usados = _imports_top_level(_RUTA.read_text(encoding="utf-8"))
    usados.discard("__future__")
    fuera = usados - set(sys.stdlib_module_names)
    assert not fuera, (
        f"scripts/local.py importa cosas que NO son de la stdlib: {sorted(fuera)}. "
        "Tiene que correr con el Python del sistema antes de armar el .venv."
    )


def test_local_run_es_liviano_al_importar():
    # scripts/local_run.py usa uvicorn/contabilidad SOLO dentro de main(); a nivel
    # de módulo tiene que ser stdlib puro (arrancar.bat lo lanza con el venv, pero
    # un import pesado al cargar igual haría más frágil el arranque).
    usados = _imports_top_level((_RUTA.parent / "local_run.py").read_text(encoding="utf-8"))
    usados.discard("__future__")
    fuera = usados - set(sys.stdlib_module_names)
    assert not fuera, f"scripts/local_run.py importa fuera de la stdlib al cargar: {sorted(fuera)}"


def test_puerto_ocupado_detecta_un_listener(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        puerto = s.getsockname()[1]
        monkeypatch.setattr(local, "PORT", puerto)
        assert local._puerto_ocupado() is True
    # cerrado el socket, el puerto queda libre
    monkeypatch.setattr(local, "PORT", puerto)
    assert local._puerto_ocupado() is False


def test_responde_false_si_no_hay_servidor(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]      # puerto libre (bind sin listen)
    monkeypatch.setattr(local, "PORT", puerto)
    assert local._responde() is False


def test_matar_servidor_sin_nada_no_revienta(monkeypatch, tmp_path):
    monkeypatch.setattr(local, "PIDFILE", tmp_path / "no-existe.pid")
    monkeypatch.setattr(local, "_WIN", False)   # evita netstat/taskkill en el runner
    assert local._matar_servidor() is False


def test_dispatch_comando_desconocido():
    from unittest import mock
    with mock.patch.object(sys, "argv", ["local", "berenjena"]):
        assert local.main() == 2


def test_dispatch_default_es_arrancar(monkeypatch):
    llamado = []
    monkeypatch.setitem(local._CMDS, "arrancar", lambda: llamado.append("arrancar") or 0)
    monkeypatch.setattr(sys, "argv", ["local"])
    assert local.main() == 0
    assert llamado == ["arrancar"]


def test_arrancar_no_arranca_si_el_puerto_esta_ocupado_por_otro(monkeypatch):
    monkeypatch.setattr(local, "_responde", lambda: False)
    monkeypatch.setattr(local, "_puerto_ocupado", lambda: True)
    # no debería llamar a _asegurar_venv ni a Popen
    monkeypatch.setattr(local, "_asegurar_venv", lambda: (_ for _ in ()).throw(AssertionError("no")))
    assert local.arrancar() == 1


def test_actualizar_sin_clon_de_git_avisa_y_no_toca_nada(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(local, "RAIZ", tmp_path)          # tmp_path no tiene .git
    monkeypatch.setattr(local, "apagar", lambda: (_ for _ in ()).throw(AssertionError("no")))
    assert local.actualizar() == 1
    assert "no es un clon de Git" in capsys.readouterr().out


import pytest


@pytest.mark.parametrize("modulo_nombre", ["local", "local_run"])
def test_env_loader(modulo_nombre, tmp_path, monkeypatch):
    """Los DOS lanzadores tienen que leer el .env igual: si solo lo lee el
    servidor y no el .bat, arrancar.bat chequea el puerto equivocado."""
    import importlib
    import os
    mod = importlib.import_module(f"scripts.{modulo_nombre}")
    (tmp_path / ".env").write_text(
        'ARANDUKA_PORT=9123\n# comentario\nOTRA="con comillas"\n', encoding="utf-8")
    monkeypatch.setattr(mod, "RAIZ", tmp_path)
    monkeypatch.delenv("ARANDUKA_PORT", raising=False)
    monkeypatch.delenv("OTRA", raising=False)
    mod._cargar_env()
    assert os.environ["ARANDUKA_PORT"] == "9123"
    assert os.environ["OTRA"] == "con comillas"
    # una variable de entorno real gana sobre el .env
    monkeypatch.setenv("ARANDUKA_PORT", "8000")
    mod._cargar_env()
    assert os.environ["ARANDUKA_PORT"] == "8000"


@pytest.mark.parametrize("modulo_nombre", ["local", "local_run"])
def test_env_loader_tolera_bom(modulo_nombre, tmp_path, monkeypatch):
    """El Bloc de notas y PowerShell guardan .env con BOM UTF-8; no debe romper."""
    import importlib
    import os
    mod = importlib.import_module(f"scripts.{modulo_nombre}")
    (tmp_path / ".env").write_bytes(b"\xef\xbb\xbfARANDUKA_PORT=9200\n")
    monkeypatch.setattr(mod, "RAIZ", tmp_path)
    monkeypatch.delenv("ARANDUKA_PORT", raising=False)
    mod._cargar_env()
    assert os.environ["ARANDUKA_PORT"] == "9200"
