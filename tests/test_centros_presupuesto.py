"""Centros de costo: facturas imputadas a un centro, presupuesto y
comparativo real contra presupuesto, sábana mensual."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import asientos, centros, facturas, notas, terceros
from contabilidad.asientos import Linea
from contabilidad.centros import ErrorCentro
from contabilidad.facturas import ErrorFactura, Item


@pytest.fixture
def base(con):
    centros.crear(con, "TIENDA", "Tienda")
    centros.crear(con, "ONLINE", "Venta online")
    cli = terceros.crear(con, "CLIENTE", "Cliente SA")
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor SRL")
    return con, cli, prov


def _por_centro(con, d="2026-01-01", h="2026-12-31"):
    return {c["centro"]: c for c in centros.resultado_por_centro(con, d, h)["centros"]}


def test_factura_con_centro_llega_al_informe(base):
    con, cli, prov = base
    facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-01-10",
                       [Item("Venta", 1_100_000, 1, 0.10)], centro_costo="TIENDA")
    facturas.registrar(con, "COMPRA", prov, "001-001-0000009", "2026-01-12",
                       [Item("Bolsas", 330_000, 1, 0.10)], centro_costo="TIENDA")
    r = _por_centro(con)
    assert r["TIENDA"]["ingresos"] == 1_000_000 and r["TIENDA"]["gastos"] == 300_000
    # solo la línea de resultado lleva centro: IVA y cliente no
    fid = facturas.listar(con)[0]["id"]
    movs = asientos.obtener(con, facturas.obtener(con, fid)["asiento_id"])["movimientos"]
    assert [m["cuenta"] for m in movs if m["centro_costo"]] == ["7000"]


def test_centro_inexistente_o_inactivo(base):
    con, cli, _ = base
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "VENTA", cli, "001-001-0000002", "2026-01-10",
                           [Item("Venta", 110_000, 1, 0.10)], centro_costo="NOEXISTE")
    centros.desactivar(con, "ONLINE")
    with pytest.raises(ErrorFactura, match="desactivado"):
        facturas.registrar(con, "VENTA", cli, "001-001-0000002", "2026-01-10",
                           [Item("Venta", 110_000, 1, 0.10)], centro_costo="ONLINE")
    assert [c["codigo"] for c in centros.listar(con)] == ["TIENDA"]
    assert len(centros.listar(con, solo_activos=False)) == 2


def test_asignar_centro_despues_y_editar_lo_conserva(base):
    con, cli, _ = base
    fid = facturas.registrar(con, "VENTA", cli, "001-001-0000003", "2026-02-01",
                             [Item("Venta", 220_000, 1, 0.10)], condicion="CREDITO")
    assert "SIN ASIGNAR" in _por_centro(con)
    facturas.asignar_centro(con, fid, "ONLINE")
    assert _por_centro(con)["ONLINE"]["ingresos"] == 200_000
    assert "SIN ASIGNAR" not in _por_centro(con)
    nuevo = facturas.editar(con, fid, tercero_id=cli, numero="001-001-0000003", fecha="2026-02-02",
                            items=[Item("Venta", 330_000, 1, 0.10)], condicion="CREDITO")
    assert facturas.obtener(con, nuevo)["centro_costo"] == "ONLINE"
    assert _por_centro(con)["ONLINE"]["ingresos"] == 300_000
    facturas.asignar_centro(con, nuevo, None)
    assert "ONLINE" not in _por_centro(con)


def test_nota_de_credito_hereda_el_centro(base):
    con, cli, _ = base
    fid = facturas.registrar(con, "VENTA", cli, "001-001-0000004", "2026-03-01",
                             [Item("Venta", 1_100_000, 1, 0.10)], centro_costo="TIENDA",
                             condicion="CREDITO")
    notas.registrar(con, "NC", "VENTA", cli, "001-001-0000100", "2026-03-05",
                    [Item("Devolución", 110_000, 1, 0.10)], factura_id=fid)
    assert _por_centro(con)["TIENDA"]["ingresos"] == 900_000


def test_presupuesto_y_comparativo(base):
    con, cli, prov = base
    centros.fijar_presupuesto_anual(con, "TIENDA", 2026, ingresos=12_000_000, gastos=1_000_000)
    pp = centros.presupuesto(con, 2026)
    assert len(pp) == 12 and round(sum(p["gastos"] for p in pp), 2) == 1_000_000
    centros.fijar_presupuesto(con, "TIENDA", "2026-01", ingresos=2_000_000, gastos=50_000)  # reemplaza
    facturas.registrar(con, "VENTA", cli, "001-001-0000005", "2026-01-20",
                       [Item("Venta", 2_200_000, 1, 0.10)], centro_costo="TIENDA")
    facturas.registrar(con, "COMPRA", prov, "001-001-0000010", "2026-01-21",
                       [Item("Alquiler", 110_000, 1, 0.10)], centro_costo="TIENDA")
    facturas.registrar(con, "VENTA", cli, "001-001-0000006", "2026-02-20",   # fuera del corte
                       [Item("Venta", 2_200_000, 1, 0.10)], centro_costo="TIENDA")
    cp = centros.comparativo(con, 2026, hasta_mes=1)
    t = {c["centro"]: c for c in cp["centros"]}["TIENDA"]
    assert t["ingresos"] == {"real": 2_000_000, "presupuesto": 2_000_000, "desvio": 0, "desvio_pct": 0.0}
    assert t["gastos"]["real"] == 100_000 and t["gastos"]["desvio"] == 50_000
    assert t["gastos"]["desvio_pct"] == 100.0 and t["alerta"] is True
    assert cp["total"]["resultado"]["real"] == 1_900_000
    with pytest.raises(ErrorCentro):
        centros.comparativo(con, 2026, hasta_mes=13)
    with pytest.raises(ErrorCentro):
        centros.fijar_presupuesto(con, "TIENDA", "2026-13", ingresos=1)
    with pytest.raises(ErrorCentro):
        centros.fijar_presupuesto(con, "NOEXISTE", "2026-01", ingresos=1)


def test_resultado_mensual(base):
    con, *_ = base
    asientos.registrar(con, "2026-01-10", "x", [Linea("6290", debe=100, centro="TIENDA"),
                                                Linea("5720", haber=100)])
    asientos.registrar(con, "2026-03-10", "y", [Linea("5720", debe=500),
                                                Linea("7050", haber=500, centro="TIENDA")])
    rm = centros.resultado_mensual(con, 2026)
    t = {f["centro"]: f for f in rm["centros"]}["TIENDA"]
    assert t["meses"][0] == -100 and t["meses"][2] == 500 and t["total"] == 400
    assert rm["total"]["total"] == 400


def test_crear_duplicado_da_error_claro(base):
    con, *_ = base
    with pytest.raises(ErrorCentro, match="Ya existe"):
        centros.crear(con, "TIENDA", "Otra")
    with pytest.raises(ErrorCentro):
        centros.crear(con, "SIN ASIGNAR", "x")


def test_excel_comparativo(base):
    con, *_ = base
    from contabilidad import export_excel
    centros.fijar_presupuesto_anual(con, "TIENDA", 2026, gastos=1200)
    data = export_excel.comparativo_centros(con, "2026-01-01", "2026-06-30")
    from openpyxl import load_workbook
    import io
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Real vs Presupuesto", "Resultado mensual"]


# ---------------------------------------------------------------- por la API
@pytest.fixture
def api(control, monkeypatch):
    monkeypatch.setenv("ARANDUKA_SEGURIDAD_ACTIVA", "1")
    from contabilidad import empresas, seguridad
    seguridad.crear_primer_admin(control, "admin", "Jefa", "clave-larga-123")
    slug = empresas.crear(control, "Empresa A")["slug"]
    control.commit()
    from fastapi.testclient import TestClient
    from api import main
    with TestClient(main.app) as cli:
        tok = cli.post("/auth/login", json={"usuario": "admin",
                                            "clave": "clave-larga-123"}).json()["token"]
        cli.h = {"Authorization": f"Bearer {tok}", "X-Empresa": slug}
        yield cli


def test_api_centros_presupuesto_y_factura(api):
    h = api.h
    assert api.post("/centros", json={"codigo": "TIENDA", "nombre": "Tienda"}, headers=h).status_code == 201
    r = api.post("/centros", json={"codigo": "TIENDA", "nombre": "Otra"}, headers=h)
    assert r.status_code == 400 and "Ya existe" in r.json()["detail"]
    assert api.put("/centros/presupuesto", json={"centro": "TIENDA", "anio": 2026, "gastos": 1200},
                   headers=h).status_code == 200
    assert api.put("/centros/presupuesto", json={"centro": "TIENDA", "gastos": 1},
                   headers=h).status_code == 400
    assert len(api.get("/centros/presupuesto?anio=2026", headers=h).json()) == 12
    tid = api.post("/terceros", json={"tipo": "CLIENTE", "nombre": "Cli"}, headers=h).json()["id"]
    f = api.post("/facturas", json={
        "tipo": "VENTA", "tercero_id": tid, "numero": "001-001-0000001", "fecha": "2026-01-10",
        "items": [{"descripcion": "x", "precio_unitario": 110000, "cantidad": 1, "iva_tasa": 0.1}],
        "centro_costo": "TIENDA"}, headers=h)
    assert f.status_code == 201, f.text
    assert f.json()["centro_costo"] == "TIENDA"
    cp = api.get("/centros/comparativo?anio=2026&hasta_mes=1", headers=h).json()
    assert cp["centros"][0]["ingresos"]["real"] == 100000
    assert api.get("/centros/mensual?anio=2026", headers=h).json()["total"]["total"] == 100000
    assert api.patch(f"/facturas/{f.json()['id']}/centro", json={"centro_costo": None},
                     headers=h).status_code == 200
    x = api.get("/export/comparativo-centros.xlsx?hasta=2026-01-31", headers=h)
    assert x.status_code == 200 and x.content[:2] == b"PK"
    q = api.get("/activos/cuadro?valor_alta=1000&vida_util_meses=24&metodo=SUMA_DIGITOS", headers=h)
    assert [r["depreciacion"] for r in q.json()] == [666.67, 333.33]
