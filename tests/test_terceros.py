import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import terceros
from contabilidad.terceros import ErrorTercero


def test_crear_y_editar_es_exterior(con):
    tid = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    t = terceros.obtener(con, tid)
    assert t["es_exterior"] == 1

    # un proveedor local ya cargado se puede marcar "del exterior" después,
    # sin pisar el resto de la ficha
    otro = terceros.crear(con, "PROVEEDOR", "Ferretería SRL", email="x@x.com")
    terceros.editar(con, otro, es_exterior=True)
    t2 = terceros.obtener(con, otro)
    assert t2["es_exterior"] == 1 and t2["email"] == "x@x.com" and t2["nombre"] == "Ferretería SRL"

    terceros.editar(con, otro, nombre="Ferretería Nueva SRL")
    assert terceros.obtener(con, otro)["nombre"] == "Ferretería Nueva SRL"
    assert terceros.obtener(con, otro)["es_exterior"] == 1     # no se pierde con un update parcial

    with pytest.raises(ErrorTercero):
        terceros.editar(con, 999999, nombre="x")
