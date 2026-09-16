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
    assert tipos == [109, 109, 110]        # 109=factura, 110=nota de crédito (Tabla 4)
    # la NC va con importe POSITIVO y su tipo; el neto para el F120 resta
    nc = [f for f in lv["filas"] if f["tipo_comprobante"] == 110][0]
    assert nc["iva_10"] == 100_000 and nc["signo"] == -1
    assert nc["numero_asociado"]           # RG 90/2021: NC/ND exige el comprobante que corrige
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
    # RG 90/2021, Especificación Técnica (SET/DNIT, jun-2021): CSV delimitado
    # por comas, sin encabezado, RUC sin DV, montos enteros sin separador de
    # miles, 4 columnas de monto con IVA incluido (no hay columna de IVA
    # aparte), fecha dd/mm/aaaa.
    linea = mg.archivo_ventas(datos, "2026-03").splitlines()[0]
    campos = linea.split(",")
    assert len(campos) == len(mg.CAMPOS_VENTAS) == 19
    assert campos[0] == "1"                                   # tipo_registro (1=ventas)
    assert campos[1] == str(mg.TIPO_ID_RUC)                   # 11
    assert campos[2] == "80012345"                            # RUC sin DV
    assert campos[4] == str(mg.TIPO_COMPROBANTE["FAC"])        # 109
    assert campos[5] == "05/03/2026"                          # fecha dd/mm/aaaa
    assert campos[7] == "001-001-0000001"
    assert campos[8] == "11000000"                            # gravado 10% CON IVA incluido (bruto)
    assert campos[10] == "500000"                             # no gravado/exento
    assert campos[11] == "11500000"                           # total
    assert campos[12] == "1"                                  # condición: contado
    assert campos[14:17] == ["S", "S", "N"]                   # imputa IVA/IRE/IRP-RSP (sin ficha)
    assert "." not in linea                                   # sin separador de miles
    # compras lleva un campo más ("no_imputa", posición 18 — sin equivalente en ventas)
    lc = mg.archivo_compras(datos, "2026-03").splitlines()[0]
    assert len(lc.split(",")) == len(mg.CAMPOS_COMPRAS) == 20


def _nuevo_de(con, numero):
    """Crea un documento electrónico (SIFEN/e-Kuatia) suelto y devuelve su id."""
    return con.execute(
        "INSERT INTO documento_electronico (establecimiento, punto, numero, timbrado, "
        "fecha_emision, total, codigo_seguridad, cdc, xml) "
        "VALUES ('001','001',?,'12345678','2026-03-05',1100000,'123456789012',?,'<DE/>')",
        (numero, f"CDC-TEST-{numero}")).lastrowid


def _crear_factura_electronica(con, fid, numero):
    """Simula que `fid` tiene un documento electrónico propio (SIFEN/e-Kuatia)."""
    de_id = _nuevo_de(con, numero)
    con.execute("UPDATE factura SET de_id = ? WHERE id = ?", (de_id, fid))
    return de_id


def test_archivo_excluye_electronicas_y_servicio_exterior_sin_autoliquidar(con):
    # el ARCHIVO (lo que se sube a Marangatú) no debe repetir lo que Marangatú
    # ya integra solo — pero el LIBRO legal (Excel, Hechauka, el endpoint
    # /libro-ventas, el CLI) tiene que seguir mostrando todo, sin excepción
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    cli = terceros.crear(con, "CLIENTE", "Cliente A", nif=RUC_CLIENTE)
    fid = facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-03-05",
                             [Item("x", 1_100_000, 1, 0.10)], timbrado="12345678")
    _crear_factura_electronica(con, fid, "0000001")
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    facturas.registrar(con, "COMPRA", aws, "AWS-001", "2026-03-10",
                       [Item("Hosting", 500_000, 1, 0)],
                       subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=False, cuenta="6280")
    assert mg.archivo_ventas(con, "2026-03") == ""
    assert mg.archivo_compras(con, "2026-03") == ""
    # el libro legal sigue mostrando ambos comprobantes
    assert len(mg.libro_ventas(con, "2026-03")["filas"]) == 1
    assert len(mg.libro_compras(con, "2026-03")["filas"]) == 1


def test_archivo_excluye_nota_electronica(con):
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    cli = terceros.crear(con, "CLIENTE", "Cliente A", nif=RUC_CLIENTE)
    fid = facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-03-05",
                             [Item("x", 1_100_000, 1, 0.10)], timbrado="12345678")
    nid = notas.registrar(con, "NC", "VENTA", cli, "001-001-9000001", "2026-03-06",
                          [Item("Ajuste", 220_000, 1, 0.10)], factura_id=fid,
                          timbrado="12345678", motivo="DEVOLUCION")
    con.execute("UPDATE nota SET de_id = ? WHERE id = ?", (_nuevo_de(con, "9000001"), nid))
    # la factura sigue sin de_id (no la tocamos), pero la NC sí lo tiene: solo
    # ella debe faltar en el archivo — Marangatú ya la tiene por SIFEN
    assert "001-001-0000001" in mg.archivo_ventas(con, "2026-03")
    assert "001-001-9000001" not in mg.archivo_ventas(con, "2026-03")
    assert len(mg.libro_ventas(con, "2026-03")["filas"]) == 2   # el libro legal sí las muestra


def test_archivo_incluye_importacion_y_autofactura_con_codigo_correcto(con):
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    facturas.registrar(con, "COMPRA", aws, "AWS-002", "2026-03-11",
                       [Item("Hosting", 1_000_000, 1, 0.10)],
                       subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=True, cuenta="6280")
    from contabilidad import importaciones
    prov = terceros.crear(con, "PROVEEDOR", "Aduana Prov")
    importaciones.registrar_despacho(con, prov, "DI-001", "2026-03-12",
                                     base_imponible_iva=2_000_000, iva_pagado=200_000,
                                     cuenta_bien="6000")
    lc = mg.libro_compras(con, "2026-03")["filas"]
    por_numero = {f["numero_comprobante"]: f for f in lc}
    assert por_numero["AWS-002"]["tipo_comprobante"] == mg.TIPO_COMPROBANTE["AUTOFACTURA"]
    assert por_numero["DI-001"]["tipo_comprobante"] == mg.TIPO_COMPROBANTE["DESPACHO_IMPORTACION"]
    assert por_numero["DI-001"]["moneda_extranjera"] == "S"
    assert por_numero["AWS-002"]["moneda_extranjera"] == "S"   # también es una operación con el exterior
    # proveedor exterior con nombre conocido y sin RUC: no es "SIN NOMBRE"
    assert por_numero["AWS-002"]["tipo_identificacion"] == mg.TIPO_ID_TRIBUTARIA_EXTERIOR


def test_archivo_total_autofactura_cuadra_con_las_columnas(con):
    # el IVA autoliquidado SÍ va en gravado_10 (columna "con IVA incluido") del
    # archivo, así que 'total' tiene que incluirlo también o la fila queda
    # internamente inconsistente (columnas suman más que el total declarado)
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    facturas.registrar(con, "COMPRA", aws, "AWS-002", "2026-03-11",
                       [Item("Hosting", 1_000_000, 1, 0.10)],
                       subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=True, cuenta="6280")
    linea = mg.archivo_compras(con, "2026-03").splitlines()[0]
    campos = linea.split(",")
    gravado_10, exento, total = int(campos[8]), int(campos[10]), int(campos[11])
    assert gravado_10 == 1_100_000       # 1.000.000 base + 100.000 IVA autoliquidado
    assert total == gravado_10 + exento  # 'total' tiene que cuadrar con las columnas


def test_servicio_exterior_exenta_autoliquidada_no_se_excluye_por_error(con):
    # antes, "no autoliquidada" se inferia de iva_10=iva_5=0 — lo mismo que
    # produce un ítem EXENTA (0%) legítimo, así que una compra exenta y SÍ
    # autoliquidada (aunque no haya nada de IVA que autoliquidar) desaparecía
    # por error. Ahora se usa la columna `autoliquidar_iva` persistida.
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    facturas.registrar(con, "COMPRA", aws, "AWS-003", "2026-03-11",
                       [Item("Consultoría exenta", 500_000, 1, 0)],
                       subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=True, cuenta="6280")
    assert "AWS-003" in mg.archivo_compras(con, "2026-03")


def test_imputa_irp_rsp_cubre_resimple(con):
    assert mg._imputa_flags({"regimen_iva": "general", "regimen_renta": "resimple"}) == ("S", "N", "S")
    assert mg._imputa_flags({"regimen_iva": "general", "regimen_renta": "irp"}) == ("S", "N", "S")


def test_validacion_detecta_problemas(con):
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    prov = terceros.crear(con, "PROVEEDOR", "Sin RUC")   # proveedor sin RUC
    facturas.registrar(con, "COMPRA", prov, "1-1-1", "2026-03-10",
                       [Item("x", 1_100_000, 1, 0.10)], timbrado="123", condicion="CONTADO")
    v = mg.validar(con, "2026-03")
    assert not v["ok"]
    problemas = " ".join(e["problema"] for e in v["errores"])
    assert "RUC" in problemas and "formato" in problemas and "timbrado" in problemas


def test_validacion_no_marca_falso_positivo_con_exportacion(con):
    """La 'suma de columnas' tiene que incluir el bucket exportación — si no,
    cualquier venta de exportación se marcaba como 'no da el total'."""
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    cli = terceros.crear(con, "CLIENTE", "Exportadora SA", nif=RUC_CLIENTE)
    facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-03-05",
                       [Item("Soja", 10_000_000, 1, 0, afectacion_iva="EXPORTACION"),
                        Item("Local", 1_100_000, 1, 0.10)],
                       timbrado="12345678", condicion="CONTADO")
    v = mg.validar(con, "2026-03")
    assert not any("no da el total" in e["problema"] for e in v["errores"]), v["errores"]


def test_paquete_zip(datos):
    import io
    import zipfile
    data = mg.paquete_marangatu(datos, "2026-03")
    z = zipfile.ZipFile(io.BytesIO(data))
    # <RUC sin DV>_REG_MMAAAA_XXXXX (RG 90/2021) — el zip combinado es solo
    # para descarga cómoda; cada .txt hay que re-zipearlo aparte al subir
    assert set(z.namelist()) == {
        "80017578_REG_032026_V0001.txt", "80017578_REG_032026_C0001.txt", "validacion.txt",
    }
    assert z.read("validacion.txt").startswith(b"Sin observaciones")


def test_validacion_marca_nc_sin_comprobante_asociado(con):
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    cli = terceros.crear(con, "CLIENTE", "Cliente A", nif=RUC_CLIENTE)
    notas.registrar(con, "NC", "VENTA", cli, "001-001-9000001", "2026-03-05",
                    [Item("Ajuste", 1_100_000, 1, 0.10)], timbrado="12345678",
                    aplicar_a_documento=False)   # sin factura_id: no hay comprobante que corrija
    v = mg.validar(con, "2026-03")
    assert any("sin el comprobante que corrige" in e["problema"] for e in v["errores"])


def test_formulario_120(datos):
    f = mg.formulario_120(datos, "2026-03")
    assert f["total_debito_fiscal"] == 1_100_000
    assert f["total_credito_fiscal"] == 400_000
    # el crédito ahora se prorratea de verdad (Ley 6380 art. 87/88): hay ventas
    # exentas (500.000 de 11.500.000 gravadas+exentas) -> factor 0,9565
    assert f["credito_fiscal_deducible"] == 382_600
    assert round(f["prorrateo"]["factor"], 4) == 0.9565
    assert f["iva_a_pagar"] == 717_400 and f["saldo_a_favor"] == 0
    assert f["resultado"] == "A PAGAR"
    assert f["saldo_favor_anterior_origen"] == "SIN_DATOS"   # sin período anterior confirmado ni con datos


def test_formulario_120_saldo_a_favor(datos):
    f = mg.formulario_120(datos, "2026-03", saldo_favor_anterior=2_000_000)
    assert f["iva_a_pagar"] == 0
    assert f["saldo_a_favor"] == 1_282_600     # 1.1M débito - 0,3826M crédito deducible - 2.0M
    assert f["resultado"] == "SALDO A FAVOR"
    assert f["saldo_favor_anterior_origen"] == "MANUAL"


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


def test_export_declaracion_iva_usa_el_credito_deducible(datos):
    """El .xlsx que el estudio realmente presenta tiene que reflejar el
    prorrateo, no el crédito crudo (gap cerrado en export_excel.py)."""
    import io
    import openpyxl
    from contabilidad import export_excel
    data = export_excel.declaracion_iva(datos, "2026-03-01", "2026-03-31")
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
    ws = wb["Formulario 120"]
    valores = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, (int, float))]
    assert any(abs(v - 382_600) < 1 for v in valores), "no aparece el crédito fiscal deducible (382.600)"
    etiquetas = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    assert any("deducible" in (e or "").lower() for e in etiquetas)


def test_paridad_libro_marangatu_vs_libros_fiscales(datos):
    """Blinda contra que las dos consultas SQL (marangatu._libro vs
    libros_fiscales.libro_iva_ventas) diverjan a futuro."""
    from contabilidad import libros_fiscales as lf
    d, h = "2026-03-01", "2026-03-31"
    mv = mg._libro(datos, "VENTA", "2026-03")["totales"]
    lv = lf.libro_iva_ventas(datos, d, h)["totales"]
    for k in ("gravado_10", "iva_10", "gravado_5", "iva_5", "exento", "exportacion"):
        assert round(mv[k], 2) == round(lv.get(k, 0.0), 2), k


def test_saldo_a_favor_arrastra_en_cadena_sin_confirmar(con):
    """Tres meses seguidos, ninguno confirmado: el arrastre no debe asumir 0
    apenas el mes anterior no esté confirmado — tiene que caminar la cadena."""
    config.set(con, "fe_ruc", "80017578"); config.set(con, "fe_dv", "6")
    cli = terceros.crear(con, "CLIENTE", "Aurora SA", nif=RUC_CLIENTE)
    # enero: mucho crédito, poco débito -> saldo a favor
    prov = terceros.crear(con, "PROVEEDOR", "Sur SRL", nif=RUC_PROV)
    facturas.registrar(con, "COMPRA", prov, "C-1", "2026-01-10",
                       [Item("Insumo", 11_000_000, 1, 0.10)], condicion="CREDITO", cuenta="6000")
    facturas.registrar(con, "VENTA", cli, "V-1", "2026-01-15",
                       [Item("Venta chica", 1_100_000, 1, 0.10)], condicion="CONTADO")
    f_ene = mg.formulario_120(con, "2026-01")
    assert f_ene["resultado"] == "SALDO A FAVOR" and f_ene["saldo_a_favor"] > 0

    # febrero: sin comprobantes propios -> el arrastre tiene que seguir viendo
    # el saldo de enero (no resetear a 0 solo porque enero no está "confirmado")
    f_feb = mg.formulario_120(con, "2026-02")
    assert f_feb["saldo_favor_anterior"] == f_ene["saldo_a_favor"]
    assert f_feb["saldo_favor_anterior_origen"] == "ESTIMADO"

    # marzo: idem, arrastrando lo que quedó de febrero (= lo de enero, sin movimiento)
    f_mar = mg.formulario_120(con, "2026-03")
    assert f_mar["saldo_favor_anterior"] == f_ene["saldo_a_favor"]


def test_confirmar_y_reabrir_declaracion(datos):
    r = mg.confirmar_declaracion(datos, "2026-03", usuario="ana")
    assert r["confirmado"] == 1 and r["periodo"] == "2026-03"
    assert r["periodos_a_revisar"] == []
    hist = datos.execute(
        "SELECT accion, usuario FROM declaracion_iva_historial WHERE periodo='2026-03'").fetchall()
    assert [dict(h) for h in hist] == [{"accion": "CONFIRMADA", "usuario": "ana"}]

    # el mes siguiente arrastra el saldo confirmado automáticamente
    facturas.registrar(datos, "VENTA", terceros.crear(datos, "CLIENTE", "Otro"),
                       "V-99", "2026-04-05", [Item("x", 1_100_000, 1, 0.10)], condicion="CONTADO")
    f_abr = mg.formulario_120(datos, "2026-04")
    assert f_abr["saldo_favor_anterior_origen"] == "CONFIRMADO"
    assert f_abr["saldo_favor_anterior"] == r["saldo_a_favor"]

    mg.reabrir_periodo(datos, "2026-03", usuario="ana")
    assert mg.obtener_declaracion(datos, "2026-03")["confirmado"] == 0
    hist2 = datos.execute(
        "SELECT accion FROM declaracion_iva_historial WHERE periodo='2026-03' ORDER BY id").fetchall()
    assert [h["accion"] for h in hist2] == ["CONFIRMADA", "REABIERTA"]

    with pytest.raises(ErrorMarangatu):
        mg.reabrir_periodo(datos, "2099-01")


def test_confirmar_periodos_historicos(datos):
    r = mg.confirmar_periodos_historicos(datos, "2026-03", "2026-04")
    periodos = sorted(x["periodo"] for x in r)
    assert periodos == ["2026-03", "2026-04"]     # 2026-04 tiene 1 factura fuera del período de `datos`
    assert all(x["confirmado"] == 1 for x in r)


# ---------------- OCR: detección compra vs venta ----------------
def test_ocr_detecta_dos_rucs():
    c = ocr.parsear_texto(
        "MI EMPRESA SA\nRUC: 80017578-6  Timbrado: 12345678\n"
        "FACTURA 001-001-0000123\nCliente: Aurora SA  RUC: 80012345-6\n"
        "Total: 1.100.000")
    assert c["ruc_emisor"] == "80017578-6"
    assert c["ruc_receptor"] == "80012345-6"
