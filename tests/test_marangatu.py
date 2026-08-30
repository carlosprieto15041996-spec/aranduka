import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import (cuentas, asientos, terceros, facturas, notas, config,
                          marangatu as mg, ocr, ruc)
from contabilidad.facturas import Item
from contabilidad.marangatu import ErrorMarangatu

RUC_EMPRESA = ruc.con_dv("80017578")     # RUC propio con DV válido
RUC_CLIENTE = ruc.con_dv("80012345")
RUC_PROV = ruc.con_dv("80055555")


@pytest.fixture
def datos(con):
    config.set(con, "fe_ruc", "80017578")
    config.set(con, "fe_dv", RUC_EMPRESA.split("-")[1])
    config.set(con, "fe_razon_social", "MI EMPRESA SA")
    cli = terceros.crear(con, "CLIENTE", "Aurora SA", nif=RUC_CLIENTE)
    prov = terceros.crear(con, "PROVEEDOR", "Sur SRL", nif=RUC_PROV)
    facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-03-05",
                       [Item("Merc", 11_000_000, 1, 0.10), Item("Exento", 500_000, 1, 0)],
                       timbrado="12345678", condicion="CONTADO")
    fv2 = facturas.registrar(con, "VENTA", cli, "001-001-0000002", "2026-03-20",
                             [Item("Serv", 2_200_000, 1, 0.10)], timbrado="12345678",
                             condicion="CREDITO")
    notas.registrar(con, "NC", "VENTA", cli, "001-001-9000001", "2026-03-25",
                    [Item("Devolución", 1_100_000, 1, 0.10)], factura_id=fv2,
                    timbrado="12345678", motivo="DEVOLUCION")
    facturas.registrar(con, "COMPRA", prov, "002-001-0000010", "2026-03-10",
                       [Item("Insumo", 4_400_000, 1, 0.10)], timbrado="99999999",
                       condicion="CREDITO", cuenta="6000")
    # fuera del período
    facturas.registrar(con, "VENTA", cli, "001-001-0000009", "2026-04-01",
                       [Item("Abril", 1_000_000, 1, 0.10)], condicion="CONTADO")
    return con


def test_libro_ventas_del_periodo(datos):
    lv = mg.libro_ventas(datos, "2026-03")
    assert len(lv["filas"]) == 3           # 2 facturas + 1 NC, sin la de abril
    tipos = sorted(f["tipo_comprobante"] for f in lv["filas"])
    assert tipos == [1, 1, 3]              # 1=factura, 3=nota de crédito
    # la NC va con importe POSITIVO y su tipo; el neto para el F120 resta
    nc = [f for f in lv["filas"] if f["tipo_comprobante"] == 3][0]
    assert nc["iva_10"] == 100_000 and nc["signo"] == -1
    # totales netos (para el formulario 120): 10M + 2M - 1M = 11M ; IVA 1.1M
    assert lv["totales"]["gravado_10"] == 11_000_000
    assert lv["totales"]["iva_10"] == 1_100_000
    assert lv["totales"]["exento"] == 500_000
    fila = lv["filas"][0]
    assert fila["identificacion"] == "80012345" and fila["dv"] == RUC_CLIENTE.split("-")[1]
    assert fila["tipo_identificacion"] == mg.TIPO_ID_RUC
    assert fila["condicion"] == 1          # contado


def test_libro_compras(datos):
    lc = mg.libro_compras(datos, "2026-03")
    assert len(lc["filas"]) == 1
    assert lc["totales"]["iva_10"] == 400_000
    assert lc["filas"][0]["condicion"] == 2   # crédito


def test_archivo_set_formato(datos):
    linea = mg.archivo_ventas(datos, "2026-03").splitlines()[0]
    campos = linea.split("|")
    assert len(campos) == len(mg.CAMPOS_VENTAS)
    assert campos[0] == "1"                       # tipo_registro
    assert campos[1] == str(mg.TIPO_ID_RUC)
    assert campos[2] == "80012345"                # RUC sin DV
    assert campos[4] == "05/03/2026"              # fecha dd/mm/aaaa
    assert campos[5] == "1"                       # factura
    assert campos[7] == "001-001-0000001"
    assert "." not in linea and "," not in linea  # importes enteros, sin separadores
    # compras lleva un campo más (condición)
    lc = mg.archivo_compras(datos, "2026-03").splitlines()[0]
    assert len(lc.split("|")) == len(mg.CAMPOS_COMPRAS)


def test_validacion_detecta_problemas(con):
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    prov = terceros.crear(con, "PROVEEDOR", "Sin RUC")   # proveedor sin RUC
    facturas.registrar(con, "COMPRA", prov, "1-1-1", "2026-03-10",
                       [Item("x", 1_100_000, 1, 0.10)], timbrado="123", condicion="CONTADO")
    v = mg.validar(con, "2026-03")
    assert not v["ok"]
    problemas = " ".join(e["problema"] for e in v["errores"])
    assert "RUC" in problemas and "formato" in problemas and "timbrado" in problemas


def test_paquete_zip(datos):
    import io
    import zipfile
    data = mg.paquete_marangatu(datos, "2026-03")
    z = zipfile.ZipFile(io.BytesIO(data))
    assert set(z.namelist()) == {"ventas_202603.txt", "compras_202603.txt", "validacion.txt"}
    assert z.read("validacion.txt").startswith(b"Sin observaciones")


def test_formulario_120(datos):
    f = mg.formulario_120(datos, "2026-03")
    assert f["total_debito_fiscal"] == 1_100_000
    assert f["total_credito_fiscal"] == 400_000
    assert f["iva_a_pagar"] == 700_000 and f["saldo_a_favor"] == 0
    assert f["resultado"] == "A PAGAR"


def test_formulario_120_saldo_a_favor(datos):
    f = mg.formulario_120(datos, "2026-03", saldo_favor_anterior=2_000_000)
    assert f["iva_a_pagar"] == 0
    assert f["saldo_a_favor"] == 1_300_000     # 1.1M débito - 0.4M crédito - 2.0M
    assert f["resultado"] == "SALDO A FAVOR"


def test_declaracion_mensual_y_periodo_invalido(datos):
    d = mg.declaracion_mensual(datos, "2026-03")
    assert d["comprobantes"] == {"ventas": 3, "compras": 1}
    assert d["empresa"]["ruc"] == "80017578-6"
    assert d["validacion"]["ok"]          # los datos de la fixture son válidos
    with pytest.raises(ErrorMarangatu):
        mg.libro_ventas(datos, "2026")


def test_export_declaracion_iva(datos):
    from contabilidad import export_excel
    data = export_excel.declaracion_iva(datos, "2026-03-01", "2026-03-31")
    assert data[:2] == b"PK" and len(data) > 4000


# ---------------- OCR: detección compra vs venta ----------------
def test_ocr_detecta_dos_rucs():
    c = ocr.parsear_texto(
        "MI EMPRESA SA\nRUC: 80017578-6  Timbrado: 12345678\n"
        "FACTURA 001-001-0000123\nCliente: Aurora SA  RUC: 80012345-6\n"
        "Total: 1.100.000")
    assert c["ruc_emisor"] == "80017578-6"
    assert c["ruc_receptor"] == "80012345-6"
