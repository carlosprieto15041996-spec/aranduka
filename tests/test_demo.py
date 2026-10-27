"""`scripts.demo` carga los datos en una empresa visible desde la web."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_demo_crea_la_empresa_y_carga_sus_datos(control):
    from contabilidad import reportes
    from contabilidad.db import conectar_empresa
    from scripts import demo
    demo.main()
    fila = control.execute("SELECT slug FROM empresa WHERE nombre = 'Demo SA'").fetchone()
    assert fila is not None
    c = conectar_empresa(fila[0])
    try:
        assert c.execute("SELECT COUNT(*) FROM factura").fetchone()[0] > 0
        assert reportes.balance_comprobacion(c)["cuadra"]
    finally:
        c.close()
    demo.main()     # segunda vez: no duplica
    assert control.execute("SELECT COUNT(*) FROM empresa WHERE nombre = 'Demo SA'").fetchone()[0] == 1
