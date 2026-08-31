"""Padrón RUC: caché local, búsqueda por nombre e importación del archivo DNIT."""
import io
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import padron
from contabilidad.db import conectar, inicializar


@pytest.fixture
def control(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CONTABILIDAD_DB", str(tmp_path / "control.db"))
    from contabilidad import db as _db
    _db._INICIALIZADAS.clear()
    c = conectar(); inicializar(c)
    yield c
    c.close()


def test_cache_local(control):
    padron.guardar(control, "80012345", "Comercial Aurora SA", "ACTIVO", "manual")
    r = padron.consultar(control, "80012345-0", online=False)
    assert r["nombre"] == "Comercial Aurora SA"
    assert r["dv"] == 0 and r["ruc_completo"] == "80012345-0"
    assert r["activo"] is True


def test_consultar_sin_datos_devuelve_dv(control):
    r = padron.consultar(control, "80069090", online=False)
    assert r["nombre"] is None and r["dv"] == 7


def test_buscar_por_nombre(control):
    padron.guardar(control, "80012345", "Panaderia Nanduti SA", "ACTIVO", "padron")
    padron.guardar(control, "80099999", "Otra Cosa SRL", "CANCELADO", "padron")
    res = padron.buscar_por_nombre(control, "nandu")
    assert len(res) == 1 and res[0]["ruc"] == "80012345"


def test_importar_padron(control):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ruc0.txt",
                   "80012340|EMPRESA CERO SA|9|0|ACTIVO\n"
                   "80012350|EMPRESA DIEZ SRL|1|123|SUSPENSION\n")
    r = padron.importar_padron(control, [buf.getvalue()])
    assert r["importados"] == 2
    assert padron.consultar(control, "80012340", online=False)["nombre"] == "EMPRESA CERO SA"
