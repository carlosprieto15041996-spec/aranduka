"""Padrón RUC: caché local, búsqueda por nombre e importación del archivo DNIT.

Usa el fixture `con` compartido de conftest.py (no uno propio): así corre de
verdad contra PostgreSQL en el leg de portabilidad de CI en vez de forzar
SQLite en silencio — la búsqueda por nombre depende de un LIKE case-sensitive
distinto entre los dos motores, exactamente el tipo de cosa que este archivo
tiene que validar contra los dos.
"""
import io
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import padron


def test_cache_local(con):
    padron.guardar(con, "80012345", "Comercial Aurora SA", "ACTIVO", "manual")
    r = padron.consultar(con, "80012345-0", online=False)
    assert r["nombre"] == "Comercial Aurora SA"
    assert r["dv"] == 0 and r["ruc_completo"] == "80012345-0"
    assert r["activo"] is True


def test_consultar_sin_datos_devuelve_dv(con):
    r = padron.consultar(con, "80069090", online=False)
    assert r["nombre"] is None and r["dv"] == 7


def test_buscar_por_nombre(con):
    padron.guardar(con, "80012345", "Panaderia Nanduti SA", "ACTIVO", "padron")
    padron.guardar(con, "80099999", "Otra Cosa SRL", "CANCELADO", "padron")
    res = padron.buscar_por_nombre(con, "nandu")
    assert len(res) == 1 and res[0]["ruc"] == "80012345"


def test_importar_padron(con):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ruc0.txt",
                   "80012340|EMPRESA CERO SA|9|0|ACTIVO\n"
                   "80012350|EMPRESA DIEZ SRL|1|123|SUSPENSION\n")
    r = padron.importar_padron(con, [buf.getvalue()])
    assert r["importados"] == 2
    assert padron.consultar(con, "80012340", online=False)["nombre"] == "EMPRESA CERO SA"
