import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import terceros, facturas, config, hechauka as he, ruc
from contabilidad.facturas import Item

RUC_EMPRESA = ruc.con_dv("80017578")
RUC_CLIENTE = ruc.con_dv("80012345")
RUC_PROV = ruc.con_dv("80055555")


@pytest.fixture
def datos(con):
    config.set(con, "fe_ruc", "80017578")
    config.set(con, "fe_dv", RUC_EMPRESA.split("-")[1])
    config.set(con, "fe_razon_social", "MI EMPRESA SA")
    config.set(con, "fe_tipo_contribuyente", "2")
    cli = terceros.crear(con, "CLIENTE", "Aurora SA", nif=RUC_CLIENTE)
    prov = terceros.crear(con, "PROVEEDOR", "Sur SRL", nif=RUC_PROV)
    cf = terceros.crear(con, "CLIENTE", "Mostrador")
    facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-03-05",
                       [Item("Merc", 11_000_000, 1, 0.10), Item("Exento", 500_000, 1, 0)],
                       timbrado="12345678", condicion="CONTADO")
    facturas.registrar(con, "VENTA", cf, "001-001-0000009", "2026-03-06",
                       [Item("Venta mostrador", 550_000, 1, 0.10)], timbrado="12345678",
                       condicion="CONTADO")
    facturas.registrar(con, "COMPRA", prov, "002-001-0000050", "2026-03-10",
                       [Item("Insumo", 4_400_000, 1, 0.10)], timbrado="87654321",
                       condicion="CREDITO", cuenta="6000")
    return con


def test_hechauka_ventas(datos):
    lib = he.libro_ventas(datos, "2026-03")
    enc = lib["encabezado"]
    assert enc[0] == 1 and enc[1] == "202603" and enc[3] == 921 and enc[4] == 221
    assert enc[5] == "80017578" and enc[11] == lib["cantidad"]
    # una línea con RUC + una consolidada de consumidor final
    assert lib["cantidad"] == 2
    consol = [f for f in lib["filas"] if f["ruc"] == "44444401"][0]
    assert consol["dv"] == "7" and consol["tipo_doc"] == 0 and consol["numero"] == "0"
    assert consol["v10"] == 500_000 and consol["i10"] == 50_000
    txt = he.archivo_ventas(datos, "2026-03")
    assert "\t" in txt.splitlines()[0] and len(txt.splitlines()) == 3


def test_hechauka_compras(datos):
    lib = he.libro_compras(datos, "2026-03")
    assert lib["encabezado"][3] == 911 and lib["encabezado"][4] == 211
    f = lib["filas"][0]
    assert f["ruc"] == "80055555" and f["tipo_doc"] == 1 and f["cond"] == 2
    assert f["grav_10"] == 4_000_000 and f["iva_10"] == 400_000
    assert f["tipo_op"] == 8
    # monto total del encabezado = base sin IVA
    assert lib["encabezado"][12] == 4_000_000


def test_hechauka_sin_movimiento(con):
    config.set(con, "fe_ruc", "80017578")
    lib = he.libro_ventas(con, "2026-05")
    assert lib["cantidad"] == 0 and lib["encabezado"][12] == 0
    assert len(he.archivo_ventas(con, "2026-05").splitlines()) == 1


def test_hechauka_paquete_zip(datos):
    import io, zipfile
    z = zipfile.ZipFile(io.BytesIO(he.paquete_hechauka(datos, "2026-03")))
    assert sorted(n.split("_")[1] for n in z.namelist()) == ["211", "221"]


def test_endpoints_hechauka_y_reimputar(con):
    """Las rutas /hechauka/{p}/paquete.zip y /hechauka/{p}/{libro} no se pisan;
    PATCH /facturas/{id}/cuenta responde."""
    from fastapi.testclient import TestClient
    from api.main import app
    from contabilidad import terceros, facturas
    from contabilidad.facturas import Item
    config.set(con, "fe_ruc", "80017578")
    prov = terceros.crear(con, "PROVEEDOR", "Prov Librería")
    fid = facturas.registrar(con, "COMPRA", prov, "001-001-0000001", "2026-03-05",
                             [Item("x", 1_100_000, 1, 0.10)], condicion="CREDITO", cuenta="6000")
    c = TestClient(app)
    assert c.get("/hechauka/2026-03/paquete.zip").headers["content-type"] == "application/zip"
    assert c.get("/hechauka/2026-03/compras/archivo").status_code == 200
    assert c.get("/hechauka/2026-03/ventas").status_code == 200
    assert c.get("/hechauka/2026-03/xxx").status_code == 404
    r = c.patch(f"/facturas/{fid}/cuenta", json={"cuenta": "6240"})
    assert r.status_code == 200 and r.json()["cuenta"] == "6240"
    assert c.patch(f"/facturas/{fid}/cuenta", json={"cuenta": "4000"}).status_code == 400
