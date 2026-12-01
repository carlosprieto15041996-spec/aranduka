import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import (conectar, inicializar, cuentas, asientos, terceros, facturas,
                          libros_fiscales as lf, ocr)
from contabilidad.facturas import Item, ErrorFactura
from contabilidad.plan_base import PLAN_BASE


# ---------------- cálculo de totales ----------------
def test_totales_desglose_iva():
    t = facturas.calcular_totales([
        Item("Producto A", 1_100_000, 1, 0.10),      # base 1.000.000 + IVA 100.000
        Item("Servicio B", 1_050_000, 1, 0.05),      # base 1.000.000 + IVA 50.000
        Item("Libro", 200_000, 1, 0),                # exento
    ], dec=0)
    assert t["gravado_10"] == 1_000_000 and t["iva_10"] == 100_000
    assert t["gravado_5"] == 1_000_000 and t["iva_5"] == 50_000
    assert t["exento"] == 200_000 and t["total"] == 2_350_000


# ---------------- factura de venta ----------------
def test_factura_venta_contado(con):
    cli = terceros.crear(con, "CLIENTE", "Comercial Aurora SA", nif="80012345-6")
    fid = facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-01-15",
                             [Item("Mercadería", 5_500_000, 1, 0.10)], condicion="CONTADO")
    f = facturas.obtener(con, fid)
    assert f["total"] == 5_500_000 and f["iva_10"] == 500_000
    assert f["estado_cobro"] == "SALDADO"           # contado -> cobrado
    a = asientos.obtener(con, f["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["4300"] == (5_500_000, 0)
    assert movs["7000"] == (0, 5_000_000)
    assert movs["4750"] == (0, 500_000)


def test_factura_compra_credito_queda_pendiente(con):
    prov = terceros.crear(con, "PROVEEDOR", "Distribuidora del Este SRL", nif="80098765-4")
    fid = facturas.registrar(con, "COMPRA", prov, "002-001-0000050", "2026-01-10",
                             [Item("Insumos", 3_300_000, 1, 0.10)], condicion="CREDITO",
                             cuenta="6000")
    f = facturas.obtener(con, fid)
    assert f["pendiente"] == 3_300_000 and f["estado_cobro"] == "PENDIENTE"
    a = asientos.obtener(con, f["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["6000"][0] == 3_000_000 and movs["4700"][0] == 300_000
    assert movs["4000"][1] == 3_300_000


def test_tipo_tercero_incorrecto(con):
    prov = terceros.crear(con, "PROVEEDOR", "Prov X")
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "VENTA", prov, "F1", "2026-01-15",
                           [Item("x", 100_000, 1, 0.10)])


def test_listar_ordena_por_fecha(con):
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    facturas.registrar(con, "VENTA", cli, "F3", "2026-03-10", [Item("c", 100_000, 1, 0.10)])
    facturas.registrar(con, "VENTA", cli, "F1", "2026-01-05", [Item("a", 100_000, 1, 0.10)])
    facturas.registrar(con, "VENTA", cli, "F2", "2026-02-20", [Item("b", 100_000, 1, 0.10)])
    asc = [f["fecha"] for f in facturas.listar(con)]
    assert asc == ["2026-01-05", "2026-02-20", "2026-03-10"]
    desc = [f["fecha"] for f in facturas.listar(con, orden="desc")]
    assert desc == ["2026-03-10", "2026-02-20", "2026-01-05"]


def test_numero_duplicado(con):
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    facturas.registrar(con, "VENTA", cli, "F1", "2026-01-15", [Item("x", 100_000, 1, 0.10)])
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "VENTA", cli, "F1", "2026-02-15", [Item("y", 200_000, 1, 0.10)])


def test_anular_factura_revierte(con):
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    fid = facturas.registrar(con, "VENTA", cli, "F1", "2026-01-15",
                             [Item("x", 1_100_000, 1, 0.10)], condicion="CREDITO")
    aid = facturas.obtener(con, fid)["asiento_id"]
    facturas.anular(con, fid)
    assert facturas.obtener(con, fid)["estado"] == "ANULADA"
    assert asientos.obtener(con, aid)["anulado"] == 1


def test_editar_factura_sin_movimientos(con):
    prov = terceros.crear(con, "PROVEEDOR", "Prov B", nif="80098765-4")
    fid = facturas.registrar(con, "COMPRA", prov, "C1", "2026-02-10",
                             [Item("Insumo mal", 1_100_000, 1, 0.10)], condicion="CREDITO",
                             cuenta="6000")
    aid_viejo = facturas.obtener(con, fid)["asiento_id"]
    nid = facturas.editar(con, fid, tercero_id=prov, numero="C1", fecha="2026-02-10",
                          items=[Item("Insumo correcto", 2_200_000, 1, 0.10)],
                          condicion="CREDITO", cuenta="6000")
    f = facturas.obtener(con, nid)
    assert f["total"] == 2_200_000 and f["items"][0]["descripcion"] == "Insumo correcto"
    assert con.execute("SELECT COUNT(*) c FROM asiento WHERE id=?", (aid_viejo,)).fetchone()["c"] == 0
    assert con.execute("SELECT COUNT(*) c FROM factura WHERE id=?", (fid,)).fetchone()["c"] == 0


def test_editar_falla_no_pierde_la_factura_original(con):
    """Si el alta de la factura nueva falla, la edición se revierte entera:
    la factura original queda intacta (antes: se perdía, quedaba borrada)."""
    from contabilidad import reportes
    prov = terceros.crear(con, "PROVEEDOR", "Prov B", nif="80098765-4")
    fid = facturas.registrar(con, "COMPRA", prov, "C1", "2026-02-10",
                             [Item("Insumo original", 1_100_000, 1, 0.10)], condicion="CREDITO",
                             cuenta="6000")
    aid = facturas.obtener(con, fid)["asiento_id"]
    with pytest.raises(ErrorFactura, match="no existe"):
        facturas.editar(con, fid, tercero_id=999_999, numero="C1", fecha="2026-02-10",
                        items=[Item("Insumo nuevo", 2_200_000, 1, 0.10)],
                        condicion="CREDITO", cuenta="6000")
    # la factura original sigue ahí, con su asiento, tal cual estaba
    f = facturas.obtener(con, fid)
    assert f["total"] == 1_100_000 and f["items"][0]["descripcion"] == "Insumo original"
    assert con.execute("SELECT COUNT(*) c FROM asiento WHERE id=?", (aid,)).fetchone()["c"] == 1
    assert reportes.balance_comprobacion(con)["cuadra"]


def test_eliminar_factura(con):
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    fid = facturas.registrar(con, "VENTA", cli, "V9", "2026-02-01",
                             [Item("x", 1_100_000, 1, 0.10)], condicion="CREDITO")
    aid = facturas.obtener(con, fid)["asiento_id"]
    facturas.eliminar(con, fid)
    with pytest.raises(ErrorFactura):
        facturas.obtener(con, fid)
    # el asiento y sus movimientos también se van (no quedan huérfanos)
    assert con.execute("SELECT COUNT(*) c FROM asiento WHERE id=?", (aid,)).fetchone()["c"] == 0
    assert con.execute("SELECT COUNT(*) c FROM movimiento WHERE asiento_id=?", (aid,)).fetchone()["c"] == 0


def test_falla_a_mitad_no_deja_documento_huerfano(con):
    """Si algo falla después de crear el documento, se revierte todo y se puede reintentar."""
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor X")
    # cuenta de tesorería inexistente -> aplicar() falla en pago inmediato (CONTADO)
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "COMPRA", prov, "999-001-0000001", "2026-01-10",
                           [Item("algo", 1_100_000, 1, 0.10)], condicion="CONTADO",
                           cuenta_tesoreria="9999")
    assert con.execute("SELECT COUNT(*) c FROM documento WHERE numero=?",
                       ("999-001-0000001",)).fetchone()["c"] == 0
    assert con.execute("SELECT COUNT(*) c FROM asiento WHERE referencia=?",
                       ("999-001-0000001",)).fetchone()["c"] == 0
    # el reintento (a crédito) ahora funciona sin chocar con el índice único
    fid = facturas.registrar(con, "COMPRA", prov, "999-001-0000001", "2026-01-10",
                             [Item("algo", 1_100_000, 1, 0.10)], condicion="CREDITO")
    assert facturas.obtener(con, fid)["numero"] == "999-001-0000001"


def test_eliminar_asiento_huerfano(con):
    from contabilidad import asientos
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    fid = facturas.registrar(con, "VENTA", cli, "V1", "2026-02-01",
                             [Item("x", 1_100_000, 1, 0.10)], condicion="CREDITO")
    aid = facturas.obtener(con, fid)["asiento_id"]
    # mientras tenga factura, no se puede borrar suelto
    with pytest.raises(asientos.ErrorAsiento):
        asientos.eliminar_huerfano(con, aid)
    # dejarlo huérfano a mano (simula un borrado a medias viejo) y limpiarlo
    con.execute("UPDATE factura SET asiento_id = NULL WHERE id = ?", (fid,))
    con.execute("UPDATE documento SET asiento_id = NULL WHERE asiento_id = ?", (aid,))
    con.commit()
    asientos.eliminar_huerfano(con, aid)
    assert asientos.obtener(con, aid) is None


def test_borrar_factura_contado_revierte_tambien_el_pago(con):
    """Una factura CONTADO trae un pago automático: borrarla debe deshacerlo
    también (asiento de la factura + asiento del pago), sin dejar nada suelto."""
    from contabilidad import reportes
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    fid = facturas.registrar(con, "VENTA", cli, "V1", "2026-01-15",
                             [Item("x", 1_100_000, 1, 0.10)], condicion="CONTADO")
    assert facturas.obtener(con, fid)["estado_cobro"] == "SALDADO"
    facturas.eliminar(con, fid)
    with pytest.raises(ErrorFactura):
        facturas.obtener(con, fid)
    assert con.execute("SELECT COUNT(*) c FROM asiento").fetchone()["c"] == 0
    assert con.execute("SELECT COUNT(*) c FROM aplicacion").fetchone()["c"] == 0
    assert con.execute("SELECT COUNT(*) c FROM documento").fetchone()["c"] == 0
    assert reportes.balance_comprobacion(con)["cuadra"]


def test_no_editar_factura_con_pago_manual(con):
    """Un cobro/pago cargado a mano sí bloquea editar/borrar."""
    from contabilidad import cartera
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    fid = facturas.registrar(con, "VENTA", cli, "V1", "2026-01-15",
                             [Item("x", 1_100_000, 1, 0.10)], condicion="CREDITO")
    doc = facturas.obtener(con, fid)["documento_id"]
    cartera.aplicar(con, doc, 500_000, "2026-01-20", medio="banco")
    with pytest.raises(ErrorFactura, match="a mano"):
        facturas.eliminar(con, fid)


def test_no_borrar_factura_con_retencion(con):
    from contabilidad import retenciones
    prov = terceros.crear(con, "PROVEEDOR", "Prov R")
    fid = facturas.registrar(con, "COMPRA", prov, "C1", "2026-01-10",
                             [Item("x", 1_100_000, 1, 0.10)], condicion="CREDITO", cuenta="6000")
    doc = facturas.obtener(con, fid)["documento_id"]
    retenciones.registrar(con, "SUFRIDA", prov, "2026-01-10", ret_iva=30_000,
                          base=1_000_000, factura_id=fid, documento_id=doc)
    with pytest.raises(ErrorFactura):
        facturas.eliminar(con, fid)
    with pytest.raises(ErrorFactura):
        facturas.editar(con, fid, tercero_id=prov, numero="C1", fecha="2026-01-10",
                        items=[Item("x", 1_100_000, 1, 0.10)])


def test_sugerir_cuenta_por_rubro_de_la_ia(con):
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor X")
    assert facturas.sugerir_cuenta(con, "COMPRA", prov, rubro="combustible") == "6250"
    assert facturas.sugerir_cuenta(con, "COMPRA", prov, rubro="servicios_basicos") == "6280"
    assert facturas.sugerir_cuenta(con, "COMPRA", prov, rubro="bien_de_uso") == "2180"
    assert facturas.sugerir_cuenta(con, "VENTA", None, rubro="venta_servicios") == "7050"
    # rubro desconocido -> cae a la cascada normal (default)
    assert facturas.sugerir_cuenta(con, "COMPRA", prov, rubro="cualquiera") == "6000"
    # rubro con la dirección equivocada (la IA lo ve desde el emisor) -> se ignora
    assert facturas.sugerir_cuenta(con, "COMPRA", prov, rubro="venta_mercaderia") == "6000"
    assert facturas.sugerir_cuenta(con, "VENTA", None, rubro="mercaderia") == "7000"


def test_sugerir_cuenta_por_palabra_clave(con):
    prov = terceros.crear(con, "PROVEEDOR", "ANDE - Administración Nacional de Electricidad")
    assert facturas.sugerir_cuenta(con, "COMPRA", prov) == "6280"
    prov2 = terceros.crear(con, "PROVEEDOR", "Librería El Estudiante")
    assert facturas.sugerir_cuenta(con, "COMPRA", prov2) == "6240"
    prov3 = terceros.crear(con, "PROVEEDOR", "Ferretería Central")
    assert facturas.sugerir_cuenta(con, "COMPRA", prov3) == "6000"        # sin match -> default
    cli = terceros.crear(con, "CLIENTE", "Cliente X")
    assert facturas.sugerir_cuenta(con, "VENTA", cli,
                                   [{"descripcion": "Servicio de instalación"}]) == "7050"


def test_factura_recuerda_cuenta_del_tercero(con):
    prov = terceros.crear(con, "PROVEEDOR", "Estudio Contable Paraguay")
    fid = facturas.registrar(con, "COMPRA", prov, "001-001-0000001", "2026-01-10",
                             [Item("Honorarios enero", 1_100_000, 1, 0.10)], cuenta="6210")
    a = asientos.obtener(con, facturas.obtener(con, fid)["asiento_id"])
    assert any(m["cuenta"] == "6210" for m in a["movimientos"])
    # la próxima factura del mismo proveedor propone 6210, no la regla de honorarios
    assert facturas.sugerir_cuenta(con, "COMPRA", prov) == "6210"


def test_factura_de_año_pasado_abre_el_ejercicio(con):
    # el fixture solo abre 2024-2028; una factura de 2023 debe abrir ese ejercicio sola
    assert con.execute("SELECT 1 FROM ejercicio WHERE anio = 2023").fetchone() is None
    prov = terceros.crear(con, "PROVEEDOR", "Ñemby SA")
    fid = facturas.registrar(con, "COMPRA", prov, "001-001-0039163", "2023-05-16",
                             [Item("Insumos", 15_579_150, 1, 0.10)], condicion="CREDITO", cuenta="6000")
    assert con.execute("SELECT 1 FROM ejercicio WHERE anio = 2023").fetchone() is not None
    a = asientos.obtener(con, facturas.obtener(con, fid)["asiento_id"])
    assert a["fecha"] == "2023-05-16"


def test_reimputar_factura_desde_la_lista(con):
    prov = terceros.crear(con, "PROVEEDOR", "Cartones Yaguareté SA")
    fid = facturas.registrar(con, "COMPRA", prov, "006-017-0021456", "2026-02-20",
                             [Item("Cajas", 1_133_000, 1, 0.10)], condicion="CREDITO",
                             cuenta="6000")
    facturas.reimputar(con, fid, "6240")
    assert facturas.obtener(con, fid)["cuenta"] == "6240"
    a = asientos.obtener(con, facturas.obtener(con, fid)["asiento_id"])
    movs = {m["cuenta"] for m in a["movimientos"]}
    assert "6240" in movs and "6000" not in movs
    assert facturas.listar(con)[0]["cuenta"] == "6240"
    assert facturas.sugerir_cuenta(con, "COMPRA", prov) == "6240"   # se recordó
    with pytest.raises(ErrorFactura):
        facturas.reimputar(con, fid, "4000")                        # reservada


def test_factura_rechaza_cuenta_reservada_o_titulo(con):
    prov = terceros.crear(con, "PROVEEDOR", "Prov Z")
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "COMPRA", prov, "F1", "2026-01-10",
                           [Item("x", 100_000, 1, 0.10)], cuenta="4000")
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "COMPRA", prov, "F2", "2026-01-10",
                           [Item("x", 100_000, 1, 0.10)], cuenta="62")   # título


# ---------------- libro IVA desde facturas ----------------
def test_libro_iva_y_formulario_120(con):
    cli = terceros.crear(con, "CLIENTE", "Cliente A", nif="80012345-6")
    prov = terceros.crear(con, "PROVEEDOR", "Prov B", nif="80098765-4")
    facturas.registrar(con, "VENTA", cli, "V1", "2026-01-15",
                       [Item("Merc", 11_000_000, 1, 0.10), Item("Exento", 500_000, 1, 0)],
                       condicion="CONTADO")
    facturas.registrar(con, "COMPRA", prov, "C1", "2026-01-10",
                       [Item("Insumo", 4_400_000, 1, 0.10)], condicion="CONTADO", cuenta="6000")

    v = lf.libro_iva_ventas(con)
    assert v["totales"]["gravado_10"] == 10_000_000 and v["totales"]["iva_10"] == 1_000_000
    assert v["totales"]["exento"] == 500_000
    assert v["filas"][0]["ruc"] == "80012345-6"

    r = lf.resumen_iva(con)
    assert r["debito_fiscal"] == 1_000_000 and r["credito_fiscal"] == 400_000
    assert r["ventas"]["exento"] == 500_000
    # hay ventas exentas -> se prorratea el crédito fiscal
    assert r["prorrateo"] is not None
    assert r["prorrateo"]["factor"] == round(10_000_000 / 10_500_000, 4)
    assert r["credito_fiscal_deducible"] == round(400_000 * r["prorrateo"]["factor"], 2)
    assert r["saldo"] == round(1_000_000 - r["credito_fiscal_deducible"], 2)
    assert r["resultado"] == "A PAGAR"


# ---------------- OCR: parser ----------------
def test_parser_ocr_factura_py():
    texto = """
    DISTRIBUIDORA DEL ESTE S.R.L.
    RUC: 80098765-4       Timbrado: 12345678
    FACTURA  002-001-0000123
    Fecha: 10/01/2026     Condición de venta: CREDITO
    Gravado 10%: 3.000.000
    IVA (10%): 300.000
    Exentas: 0
    TOTAL A PAGAR: 3.300.000
    """
    c = ocr.parsear_texto(texto)
    assert c["ruc"] == "80098765-4"
    assert c["timbrado"] == "12345678"
    assert c["numero"] == "002-001-0000123"
    assert c["fecha"] == "2026-01-10"
    assert c["condicion"] == "CREDITO"
    assert c["iva_10"] == 300_000
    assert c["total"] == 3_300_000
    assert c["confianza"] >= 0.8


def test_parser_ocr_solo_total_asume_10():
    c = ocr.parsear_texto("Kiosco Doña Ramona\nTotal: 55.000")
    assert c["total"] == 55_000
    assert c["gravado_10"] == 50_000 and c["iva_10"] == 5_000


def test_ocr_vision_normaliza_manuscrita():
    # respuesta típica del modelo de visión para una factura escrita a mano
    crudo = {
        "ruc_emisor": "80012345-6", "nombre_emisor": "Almacén Doña Rosa",
        "timbrado": "T 12345678", "numero": "001-001-45", "fecha": "12/03/2026",
        "condicion": "Contado",
        "items": [
            {"descripcion": "Arroz 1kg", "cantidad": 3, "precio_unitario": 5000, "iva_tasa": 10},
            {"descripcion": "Aceite 900ml", "cantidad": 2, "precio_unitario": 12500, "iva_tasa": 0.1},
        ],
        "gravado_10": 36364, "iva_10": 3636, "gravado_5": 0, "iva_5": 0, "exento": 0,
        "total": 40000, "confianza": 0.82,
    }
    c = ocr._normalizar_vision(crudo)
    assert c["ruc_emisor"] == "80012345-6" and c["ruc"] == "80012345-6"
    assert c["timbrado"] == "12345678" and c["numero"] == "001-001-45"
    assert c["fecha"] == "2026-03-12" and c["condicion"] == "CONTADO"
    assert len(c["items"]) == 2 and c["items"][0]["iva_tasa"] == 0.10
    assert c["total"] == 40000 and c["confianza"] >= 0.8


def test_ocr_corrige_total_mal_leido():
    """El modelo leyó mal el total manuscrito (1505 en vez de 1.505.000) pero
    los subtotales impresos están bien -> el sistema reconstruye el total."""
    c = ocr._normalizar_vision({
        "numero": "001-001-0004360", "fecha": "01/09/2026",
        "gravado_10": 1368182, "iva_10": 136818,
        "total": 1505, "confianza": 1.0, "items": [],
    })
    assert 1_500_000 <= c["total"] <= 1_510_000       # ~1.505.000
    assert c["fecha"] == "2026-09-01"                 # DD/MM/AAAA, no 9 de enero


def test_ocr_kude_importes_como_texto():
    """KuDE real: el modelo devuelve los importes como texto ('20.811.600') y el
    'valor de venta' (bruto) como gravado -> se parsea y se pasa a neto."""
    c = ocr._normalizar_vision({
        "numero": "001-001-0039169", "fecha": "04/08/2026", "condicion": "Credito",
        "gravado_10": "20.811.600", "iva_10": "1.891.964", "total": "20.811.600",
        "confianza": 0.98,
        "items": [{"descripcion": "BOLSA PEBD CRISTAL", "cantidad": "8460",
                   "precio_unitario": "2.460", "iva_tasa": 0.1}],
    })
    assert c["total"] == 20_811_600
    assert c["gravado_10"] == 18_919_636 and c["iva_10"] == 1_891_964
    assert c["items"][0]["cantidad"] == 8460 and c["items"][0]["precio_unitario"] == 2460
    assert c["fecha"] == "2026-08-04" and c["confianza"] >= 0.9


def test_ocr_corrige_total_contra_los_items():
    """Sin desglose, pero los renglones suman bien -> el total sigue a los renglones."""
    c = ocr._normalizar_vision({
        "numero": "X", "total": 132000, "confianza": 1.0,
        "items": [{"descripcion": "Taladro", "cantidad": 1,
                   "precio_unitario": 1320000, "iva_tasa": 0.1}],
    })
    assert c["total"] == 1_320_000


def test_ocr_no_adivina_si_las_fuentes_se_contradicen():
    """El desglose y los renglones no coinciden entre sí, y ninguno es el otro
    con un cero de más/menos: no hay forma limpia de saber cuál tiene razón.
    El sistema NO debe 'corregir' con una adivinanza y confianza alta."""
    c = ocr._normalizar_vision({
        "numero": "X", "confianza": 0.95,
        "gravado_10": 900_000, "iva_10": 90_000, "total": 990_000,   # coherente entre sí
        "items": [{"descripcion": "algo", "cantidad": 1,             # pero NO con los renglones
                   "precio_unitario": 350_000, "iva_tasa": 0.1}],
    })
    assert c["monto_dudoso"] is True
    assert c["confianza"] <= 0.4
    # no reescaló el ítem para forzarlo a cuadrar con un total que no está confirmado
    assert c["items"][0]["precio_unitario"] == 350_000


def test_ocr_corrige_cuando_las_fuentes_coinciden_entre_si():
    """Caso normal: desglose y renglones coinciden -> no queda dudoso."""
    c = ocr._normalizar_vision({
        "numero": "X", "confianza": 0.9,
        "gravado_10": 1_000_000, "iva_10": 100_000, "total": 1_100_000,
        "items": [{"descripcion": "algo", "cantidad": 1,
                   "precio_unitario": 1_100_000, "iva_tasa": 0.1}],
    })
    assert c["monto_dudoso"] is False
    assert c["total"] == 1_100_000


def test_ocr_vision_se_usa_si_hay_key(monkeypatch, tmp_path):
    llamado = {}
    def fake(ruta, insistir_items=False):
        llamado["ruta"] = ruta
        return {"total": 99000, "confianza": 0.9, "items": [],
                "ruc_emisor": "80012345-6", "timbrado": "12345678",
                "numero": "001-001-0000001", "fecha": "2026-01-01"}
    monkeypatch.setattr(ocr, "_vision_campos", fake)
    ocr.configurar_vision("test-key")
    try:
        img = tmp_path / "factura.jpg"
        img.write_bytes(b"\xff\xd8\xff\xe0 not a real jpeg")
        r = ocr.extraer(str(img))
        assert r["motor"] == "ExtractorVision" and r["campos"]["total"] == 99000
        assert llamado["ruta"] == str(img)
    finally:
        ocr.configurar_vision("")


def test_ocr_num_formatos():
    assert ocr._num("6,600,000") == 6_600_000
    assert ocr._num("1.234.567") == 1_234_567
    assert ocr._num("1.234.567,89") == 1_234_567.89
    assert ocr._num("Gs 2.000.000") == 2_000_000
    assert ocr._num("12,50") == 12.5


def test_parser_ocr_fe_pdf_moderna():
    texto = ("FERRETERIA SAN JOSE S.A.\nRUC: 80055555-4  Timbrado: 16739521\n"
             "Factura Electronica 001-002-0000345\nFecha de emision: 2026-08-15\n"
             "Condicion: CREDITO\n"
             "CDC: 01800555551001002000003452202608151234567891\n"
             "Gravado 10%: 4.000.000   IVA (10%): 400.000\nExentas: 500.000\n"
             "Total del documento: 4.900.000\nRUC receptor: 80017726-6\n")
    c = ocr.parsear_texto(texto)
    assert c["ruc_emisor"] == "80055555-4" and c["ruc_receptor"] == "80017726-6"
    assert c["fecha"] == "2026-08-15"
    assert c["gravado_10"] == 4_000_000 and c["iva_10"] == 400_000
    assert c["exento"] == 500_000 and c["total"] == 4_900_000
    assert c["cdc"] == "01800555551001002000003452202608151234567891"
    assert c["confianza"] == 1.0


def test_extractor_pdf_disponible():
    # pypdf está en las dependencias del proyecto
    assert ocr.ExtractorPDF().disponible is True


def test_parser_ocr_items_de_tabla():
    texto = ("CARTONES YAGUARETE S.A.\nRUC 80001883-4  Timbrado 15705670\n"
             "FACTURA 006-017-0021456  Fecha 20/02/2026  Condicion: CREDITO\n"
             "10 Caja microcorrugada 45.000 450.000\n"
             "5 Lamina kraft 120.000 600.000\n"
             "IVA 10%: 105.000\nTOTAL A PAGAR Gs. 1.155.000\n")
    c = ocr.parsear_texto(texto)
    assert c["total"] == 1_155_000
    assert len(c["items"]) == 2
    # los precios se escalan para incluir el IVA y sumar exacto el total
    assert sum(i["cantidad"] * i["precio_unitario"] for i in c["items"]) == 1_155_000
    assert c["items"][0]["descripcion"].startswith("Caja") and c["items"][0]["cantidad"] == 10


def test_parser_ocr_total_grande_sin_etiqueta():
    # RUC y timbrado NO deben confundirse con el importe
    c = ocr.parsear_texto("EMPRESA X\nRUC 80112373-9  Timbrado 15705670\n"
                          "FACTURA 001-001-0000001  Fecha 10/05/2026\n"
                          "Servicios prestados\nGs 3.750.000\n")
    assert c["total"] == 3_750_000


def test_ocr_sin_motor_avisa(tmp_path):
    ocr.set_extractor(None)
    img = tmp_path / "f.png"; img.write_bytes(b"\x89PNG")
    with pytest.raises(ocr.ErrorOCR):
        ocr.extraer(str(img))


def test_ocr_extractor_personalizado(tmp_path):
    class Fake(ocr.Extractor):
        disponible = True
        def texto(self, ruta): return "RUC: 80012345-6\nFACTURA 001-001-0000009\nTotal: 110.000"
    ocr.set_extractor(Fake())
    try:
        r = ocr.extraer(str(tmp_path / "x.jpg"))
        assert r["campos"]["ruc"] == "80012345-6"
        assert r["campos"]["numero"] == "001-001-0000009"
    finally:
        ocr.set_extractor(None)


# ---------------- exportación Excel ----------------
def test_export_excel_libro_diario(con):
    from contabilidad import export_excel
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    facturas.registrar(con, "VENTA", cli, "F1", "2026-01-15",
                       [Item("x", 1_100_000, 1, 0.10)], condicion="CONTADO")
    data = export_excel.libro_diario(con, "2026-01-01", "2026-12-31")
    assert data[:2] == b"PK"       # es un .xlsx (zip)
    assert len(data) > 3000
    data2 = export_excel.libro_iva(con)
    assert data2[:2] == b"PK"


def test_export_excel_todos_los_informes(con):
    """Cada informe de DISPONIBLES genera un .xlsx válido con formato de trabajo contable:
    logo, encabezado, recuadro (bordes) y fórmulas reales."""
    import io
    import openpyxl
    from contabilidad import export_excel
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    facturas.registrar(con, "VENTA", cli, "F1", "2026-01-15",
                       [Item("x", 1_100_000, 1, 0.10)], condicion="CONTADO")
    prov = terceros.crear(con, "PROVEEDOR", "Prov B")
    facturas.registrar(con, "COMPRA", prov, "C1", "2026-01-10",
                       [Item("y", 550_000, 1, 0.10)], condicion="CREDITO")
    assert "plan-cuentas" in export_excel.DISPONIBLES

    for clave, (fn, _titulo) in export_excel.DISPONIBLES.items():
        data = fn(con, "2026-01-01", "2026-12-31")
        assert data[:2] == b"PK", f"{clave} no devolvió un .xlsx"
        wb = openpyxl.load_workbook(io.BytesIO(data))
        for ws in wb.worksheets:
            assert ws["B1"].value == export_excel._empresa(con)   # encabezado centrado
            assert len(ws._images) == 1                           # logo en la esquina
            assert any(c.border and c.border.left and c.border.left.style
                       for row in ws.iter_rows() for c in row), f"{clave}/{ws.title} sin recuadro"
            # si la hoja trae datos (celdas numéricas fuera de filas resaltadas) → debe tener fórmulas
            hay_datos = any(
                isinstance(c.value, (int, float)) and not (c.fill and c.fill.patternType)
                for row in ws.iter_rows(min_row=7) for c in row)
            hay_formula = any(
                isinstance(c.value, str) and c.value.startswith("=")
                for row in ws.iter_rows() for c in row)
            if hay_datos and clave != "plan-cuentas":
                assert hay_formula, f"{clave}/{ws.title} con datos pero sin fórmulas"


# ---------------- IVA: exportación / importación / servicio del exterior ----------------
def test_totales_exportacion_preserva_credito():
    t = facturas.calcular_totales([
        Item("Venta al exterior", 1_000_000, 1, 0, afectacion_iva="EXPORTACION"),
        Item("Venta exenta genuina", 500_000, 1, 0),   # default: EXENTA
    ], dec=0)
    assert t["exportacion"] == 1_000_000 and t["exento"] == 500_000
    assert t["total"] == 1_500_000


def test_factura_venta_con_exportacion_asiento_cuadra(con):
    cli = terceros.crear(con, "CLIENTE", "Exportadora SA")
    fid = facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-01-15",
                             [Item("Soja a Brasil", 10_000_000, 1, 0, afectacion_iva="EXPORTACION"),
                              Item("Mercadería local", 1_100_000, 1, 0.10)],
                             condicion="CONTADO")
    a = asientos.obtener(con, facturas.obtener(con, fid)["asiento_id"])
    td = round(sum(m["debe"] for m in a["movimientos"]), 2)
    th = round(sum(m["haber"] for m in a["movimientos"]), 2)
    assert td == th        # antes del fix, faltaba sumar "exportacion" a la base -> descuadraba
    assert td == 11_100_000


def test_exportacion_no_reduce_el_factor_de_prorrateo(con):
    # una exportación (tasa 0%) no debe contar como "exenta" para el prorrateo:
    # a diferencia de una exenta genuina, preserva el derecho a crédito fiscal
    cli = terceros.crear(con, "CLIENTE", "Exportadora SA")
    facturas.registrar(con, "VENTA", cli, "F1", "2026-01-15",
                       [Item("Venta gravada", 1_100_000, 1, 0.10),
                        Item("Exportación", 1_000_000, 1, 0, afectacion_iva="EXPORTACION")],
                       condicion="CONTADO")
    prov = terceros.crear(con, "PROVEEDOR", "Prov B")
    facturas.registrar(con, "COMPRA", prov, "C1", "2026-01-10",
                       [Item("Insumo", 550_000, 1, 0.10)], condicion="CREDITO")
    r = lf.resumen_iva(con, "2026-01-01", "2026-01-31")
    assert r["prorrateo"] is None   # sin ventas EXENTAS (la exportación no cuenta) -> no prorratea


def test_editar_factura_conserva_afectacion_iva(con):
    cli = terceros.crear(con, "CLIENTE", "Exportadora SA")
    fid = facturas.registrar(con, "VENTA", cli, "F1", "2026-01-15",
                             [Item("Exportación", 1_000_000, 1, 0, afectacion_iva="EXPORTACION")],
                             condicion="CONTADO")
    f = facturas.obtener(con, fid)
    assert f["items"][0]["afectacion_iva"] == "EXPORTACION"
    nuevo_id = facturas.editar(con, fid, tercero_id=cli, numero="F1", fecha="2026-01-15",
                               items=[Item(**{k: v for k, v in f["items"][0].items() if k != "importe"})])
    f2 = facturas.obtener(con, nuevo_id)
    assert f2["items"][0]["afectacion_iva"] == "EXPORTACION"   # no se degrada a EXENTA


def test_servicio_exterior_base_correcta_sin_iva_incluido(con):
    # AWS factura Gs 1.000.000 (el proveedor exterior NO cobra IVA paraguayo):
    # la base tiene que ser 1.000.000, no 909.091 (bug: tratarlo como "IVA incluido")
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    fid = facturas.registrar(con, "COMPRA", aws, "AWS-001", "2026-01-15",
                             [Item("Hosting", 1_000_000, 1, 0.10)],
                             subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=True,
                             condicion="CREDITO", cuenta="6280")
    f = facturas.obtener(con, fid)
    assert f["gravado_10"] == 1_000_000 and f["iva_10"] == 100_000
    assert f["total"] == 1_000_000     # lo que se le debe a AWS, NO 909.091 ni 1.100.000
    a = asientos.obtener(con, f["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["6280"] == (1_000_000, 0)
    assert movs["4700"] == (100_000, 0)          # IVA crédito fiscal
    assert movs["4000"] == (0, 1_000_000)        # proveedor exterior: se le debe el bruto real
    assert movs["4754"] == (0, 100_000)          # pasivo autoliquidado con el fisco (no reduce lo de AWS)
    td = round(sum(m["debe"] for m in a["movimientos"]), 2)
    th = round(sum(m["haber"] for m in a["movimientos"]), 2)
    assert td == th == 1_100_000


def test_servicio_exterior_requiere_proveedor_marcado_exterior(con):
    local = terceros.crear(con, "PROVEEDOR", "Proveedor Local SA")
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "COMPRA", local, "X-1", "2026-01-15",
                           [Item("Hosting", 1_000_000, 1, 0.10)],
                           subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=True, cuenta="6280")


def test_servicio_exterior_con_iva_exige_autoliquidar(con):
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "COMPRA", aws, "AWS-002", "2026-01-15",
                           [Item("Hosting", 1_000_000, 1, 0.10)],
                           subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=False, cuenta="6280")
    # sin IVA (iva_tasa=0) sí se puede cargar sin autoliquidar
    fid = facturas.registrar(con, "COMPRA", aws, "AWS-003", "2026-01-15",
                             [Item("Hosting sin crédito", 1_000_000, 1, 0)],
                             subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=False, cuenta="6280")
    assert facturas.obtener(con, fid)["total"] == 1_000_000


def test_venta_no_puede_tener_subtipo_distinto_de_local(con):
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "VENTA", cli, "F1", "2026-01-15",
                           [Item("x", 1_000_000, 1, 0)], subtipo="IMPORTACION")


def test_no_se_puede_editar_ni_borrar_factura_no_local(con):
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    fid = facturas.registrar(con, "COMPRA", aws, "AWS-004", "2026-01-15",
                             [Item("Hosting", 1_000_000, 1, 0)],
                             subtipo="SERVICIO_EXTERIOR", cuenta="6280")
    with pytest.raises(ErrorFactura):
        facturas.eliminar(con, fid)
    with pytest.raises(ErrorFactura):
        facturas.editar(con, fid, tercero_id=aws, numero="AWS-004", fecha="2026-01-15",
                        items=[Item("Hosting", 1_000_000, 1, 0)])


def test_servicio_exterior_autofactura_crea_retencion_practicada(con):
    # RG 76/2020: sin agente de percepción bancario, la empresa debe actuar
    # como agente de retención del IVA y emitir el comprobante — por eso
    # registrar() deja una fila `retencion` (no genera asiento propio: ya
    # está en el asiento de la factura).
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    fid = facturas.registrar(con, "COMPRA", aws, "AWS-005", "2026-01-15",
                             [Item("Hosting", 1_000_000, 1, 0.10)],
                             subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=True, cuenta="6280")
    f = facturas.obtener(con, fid)
    r = con.execute("SELECT * FROM retencion WHERE factura_id = ?", (fid,)).fetchone()
    assert r is not None
    assert r["sentido"] == "PRACTICADA" and r["tipo"] == "IVA"
    assert r["importe"] == 100_000 and r["tasa"] == 0.10 and r["base"] == 1_000_000
    assert r["asiento_id"] == f["asiento_id"] and r["asiento_auto"] == 0
    assert r["estado"] == "REGISTRADA"


def test_anular_factura_servicio_exterior_anula_la_retencion_asociada(con):
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    fid = facturas.registrar(con, "COMPRA", aws, "AWS-005", "2026-01-15",
                             [Item("Hosting", 1_000_000, 1, 0.10)],
                             subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=True, cuenta="6280")
    facturas.anular(con, fid)
    for r in con.execute("SELECT estado FROM retencion WHERE factura_id = ?", (fid,)).fetchall():
        assert r["estado"] == "ANULADA"
    assert facturas.obtener(con, fid)["estado"] == "ANULADA"


# ---------------- integración con inventario (por SKU) ----------------
def test_venta_con_sku_descuenta_stock_y_asienta_costo(con):
    from contabilidad import inventario
    pid = inventario.crear_producto(con, "SKU-1", "Producto 1", "PROMEDIO")
    inventario.entrada(con, pid, "2026-01-01", 10, 100_000)   # costo 100.000/u
    cli = terceros.crear(con, "CLIENTE", "Cliente SKU", nif="80012345-6")
    facturas.registrar(con, "VENTA", cli, "V-SKU-1", "2026-02-01",
                       [Item("Producto 1", 220_000, 2, 0.10, sku="SKU-1")],
                       condicion="CONTADO", cuenta="7000")
    v = inventario.valoracion(con, pid)["productos"][0]
    assert v["cantidad"] == 8   # 10 - 2 vendidas
    # el costo de venta (2 * 100.000) generó SU PROPIO asiento, aparte del de la venta
    costo = con.execute(
        "SELECT SUM(m.debe) FROM movimiento m JOIN asiento a ON a.id = m.asiento_id "
        "WHERE m.cuenta = '6100' AND a.anulado = 0").fetchone()[0]
    assert costo == 200_000


def test_compra_con_sku_carga_stock_sin_duplicar_asiento(con):
    from contabilidad import inventario
    pid = inventario.crear_producto(con, "SKU-2", "Producto 2", "PROMEDIO")
    prov = terceros.crear(con, "PROVEEDOR", "Prov SKU", nif="80098765-4")
    facturas.registrar(con, "COMPRA", prov, "C-SKU-1", "2026-02-01",
                       [Item("Producto 2", 110_000, 5, 0.10, sku="SKU-2"),
                        Item("Flete", 55_000, 1, 0.10)],
                       condicion="CONTADO", cuenta="6000")
    v = inventario.valoracion(con, pid)["productos"][0]
    assert v["cantidad"] == 5
    assert v["valor"] == 500_000   # 5 * 100.000 (neto de IVA)
    # la mercadería va al activo (una sola vez) y el flete a la cuenta elegida
    assert _saldo(con, "3000") == 500_000
    assert _saldo(con, "6000") == 50_000
    assert inventario.cuadre_contable(con)["diferencia"] == 0


def test_comprar_y_vender_con_sku_no_cuenta_el_costo_dos_veces(con):
    """Regresión: la compra iba a 6000 (gasto) y la venta volvía a cargar el
    costo en 6100 contra 3000 -> costo duplicado y existencias negativas."""
    from contabilidad import inventario
    inventario.crear_producto(con, "A1", "Art", "PROMEDIO")
    prov = terceros.crear(con, "PROVEEDOR", "Prov", nif="80000002-2")
    cli = terceros.crear(con, "CLIENTE", "Cli", nif="80000003-3")
    facturas.registrar(con, "COMPRA", prov, "001-001-0000010", "2026-03-01",
                       [Item("Art", 11_000, 10, 0.10, sku="A1")])
    facturas.registrar(con, "VENTA", cli, "001-001-0000020", "2026-03-02",
                       [Item("Art", 22_000, 10, 0.10, sku="A1")])
    assert _saldo(con, "3000") == 0
    assert _saldo(con, "6100") == 100_000
    assert _saldo(con, "6000") == 0


@pytest.mark.parametrize("tasa", [0.07, 10, -0.1])
def test_tasa_de_iva_invalida_se_rechaza(tasa):
    """Antes una tasa distinta de 10%/5%/0 se tomaba como exenta sin avisar."""
    with pytest.raises(ErrorFactura, match="Tasa de IVA"):
        facturas.calcular_totales([Item("x", 1000, 1, tasa)])


def test_sku_inexistente_rechaza_la_factura_entera(con):
    cli = terceros.crear(con, "CLIENTE", "Cliente X", nif="80012345-6")
    with pytest.raises(ErrorFactura, match="SKU"):
        facturas.registrar(con, "VENTA", cli, "V-SKU-2", "2026-02-01",
                           [Item("Fantasma", 100_000, 1, 0.10, sku="NO-EXISTE")],
                           condicion="CONTADO", cuenta="7000")
    assert facturas.listar(con) == []


def test_no_se_puede_anular_ni_editar_factura_con_movimiento_de_stock(con):
    from contabilidad import inventario
    pid = inventario.crear_producto(con, "SKU-4", "Producto 4", "PROMEDIO")
    inventario.entrada(con, pid, "2026-01-01", 10, 100_000)
    cli = terceros.crear(con, "CLIENTE", "Cliente Z", nif="80012345-6")
    fid = facturas.registrar(con, "VENTA", cli, "V-SKU-4", "2026-02-01",
                             [Item("Producto 4", 220_000, 1, 0.10, sku="SKU-4")],
                             condicion="CONTADO", cuenta="7000")
    with pytest.raises(ErrorFactura, match="stock"):
        facturas.anular(con, fid)
    with pytest.raises(ErrorFactura, match="stock"):
        facturas.eliminar(con, fid)
    with pytest.raises(ErrorFactura, match="stock"):
        facturas.editar(con, fid, tercero_id=cli, numero="V-SKU-4", fecha="2026-02-01",
                        items=[Item("Producto 4", 220_000, 1, 0.10)], cuenta="7000")


def test_venta_con_sku_sin_stock_rechaza_toda_la_factura(con):
    from contabilidad import inventario
    inventario.crear_producto(con, "SKU-3", "Producto 3", "PROMEDIO")
    cli = terceros.crear(con, "CLIENTE", "Cliente Y", nif="80012345-6")
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "VENTA", cli, "V-SKU-3", "2026-02-01",
                           [Item("Producto 3", 100_000, 1, 0.10, sku="SKU-3")],
                           condicion="CONTADO", cuenta="7000")
    # no queda ni la factura ni el documento de cartera (todo o nada)
    assert facturas.listar(con) == []


def _saldo(con, cuenta):
    return round(con.execute(
        "SELECT COALESCE(SUM(m.debe - m.haber), 0) FROM movimiento m "
        "JOIN asiento a ON a.id = m.asiento_id WHERE a.anulado = 0 AND m.cuenta = ?",
        (cuenta,)).fetchone()[0], 2)


def test_factura_usa_la_cuenta_de_control_del_tercero(con):
    """Regresión: la factura iba siempre a 4300/4000 pero el cobro/pago (cartera)
    usa la cuenta del tercero -> con un proveedor en 4100, 4000 quedaba inflada
    y 4100 negativa aunque la deuda estuviera saldada."""
    from contabilidad import cartera, notas
    prov = terceros.crear(con, "PROVEEDOR", "Estudio Jurídico", "80012345-6", cuenta="4100")
    fid = facturas.registrar(con, "COMPRA", prov, "001-001-0000077", "2026-03-10",
                             [Item("Honorarios", 1_100_000, 1, 0.10)], condicion="CREDITO",
                             timbrado="12345678", cuenta="6230")
    assert _saldo(con, "4100") == -1_100_000 and _saldo(con, "4000") == 0
    notas.registrar(con, "NC", "COMPRA", prov, "001-001-0000078", "2026-03-12",
                    [Item("Descuento", 110_000, 1, 0.10)], factura_id=fid, timbrado="12345678")
    doc = con.execute("SELECT documento_id FROM factura WHERE id = ?", (fid,)).fetchone()[0]
    cartera.aplicar(con, doc, 990_000, "2026-03-20")      # 1.100.000 - NC 110.000
    assert _saldo(con, "4100") == 0 and _saldo(con, "4000") == 0


# ---- controles que no dependen del modelo (avisos "revisar") ----
_BASE_OCR = {"ruc_emisor": "80012345-0", "timbrado": "12345678",
             "numero": "001-001-0000123", "fecha": "2026-09-05", "confianza": 0.9}


def test_ocr_solo_total_sin_tasas_avisa_que_supuso_10():
    c = ocr._normalizar_vision({**_BASE_OCR, "total": "1.050.000"})
    assert c["gravado_10"] == 954_545.45
    assert any("se supuso todo al 10%" in a for a in c["revisar"])
    assert c["confianza"] <= 0.8


def test_ocr_solo_total_usa_la_tasa_de_los_renglones():
    c = ocr._normalizar_vision({**_BASE_OCR, "total": "1.050.000", "items": [
        {"descripcion": "arroz", "cantidad": "1", "importe": "1.050.000", "iva_tasa": 0.05}]})
    assert c["gravado_5"] == 1_000_000 and c["iva_5"] == 50_000 and c["iva_10"] == 0
    assert c["revisar"] == [] and c["confianza"] == 1.0


def test_ocr_desglose_que_no_cuadra_mantiene_la_tasa():
    c = ocr._normalizar_vision({**_BASE_OCR, "gravado_5": "1.000.000", "iva_5": "50.000",
                                "total": "1.092.000", "items": [
        {"descripcion": "arroz", "cantidad": "1", "importe": "1.092.000", "iva_tasa": 0.05}]})
    assert c["iva_10"] == 0 and c["gravado_5"] == 1_040_000 and c["iva_5"] == 52_000
    assert any("respetando las tasas" in a for a in c["revisar"])


def test_ocr_desglose_mixto_que_no_cuadra_mantiene_proporciones():
    c = ocr.parsear_texto("Gravado 10%: 1.000.000  IVA (10%): 100.000\nExentas: 400.000\n"
                          "Total a pagar: 1.650.000")
    assert c["exento"] == 440_000 and c["gravado_10"] + c["iva_10"] == 1_210_000


def test_ocr_ruc_con_dv_invalido_avisa():
    c = ocr._normalizar_vision({**_BASE_OCR, "ruc_emisor": "80012345-9", "total": "110.000"})
    assert c["ruc_emisor"] == "80012345-9"            # no se corrige: puede ser el número
    assert any("dígito verificador sería 0" in a for a in c["revisar"])
    assert c["confianza"] <= 0.8


def test_ocr_cdc_invalido_y_fecha_futura_avisan():
    c = ocr._normalizar_vision({**_BASE_OCR, "fecha": "2099-01-01", "total": "110.000",
                                "cdc": "0" * 43 + "5"})
    textos = " ".join(c["revisar"])
    assert "CDC no es válido" in textos and "es futura" in textos


def test_ocr_lectura_limpia_no_avisa():
    c = ocr._normalizar_vision({**_BASE_OCR, "gravado_10": "100.000", "iva_10": "10.000",
                                "total": "110.000"})
    assert c["revisar"] == [] and c["confianza"] == 1.0


def test_factura_no_borra_documento_de_cartera_cargado_a_mano(con):
    """Un documento cargado a mano en cartera, con el mismo número que una
    factura nueva, se borraba (con su asiento) en silencio."""
    from contabilidad import cartera
    cli = terceros.crear(con, "CLIENTE", "Cli", "80000003-3")
    cartera.registrar_documento(con, cli, "001-001-0000099", "2026-03-01", 50000)
    with pytest.raises(Exception, match="Ya existe"):
        facturas.registrar(con, "VENTA", cli, "001-001-0000099", "2026-03-02",
                           [Item("x", 11000, 1, 0.10)], condicion="CREDITO")
    assert con.execute("SELECT COUNT(*) FROM documento").fetchone()[0] == 1


def test_edicion_fallida_no_borra_la_factura_original(con):
    """La limpieza de huérfanos comiteaba por dentro: si la edición fallaba
    después, la factura original ya estaba borrada para siempre."""
    from contabilidad.asientos import Linea
    cli = terceros.crear(con, "CLIENTE", "Cli", "80000003-3")
    fid = facturas.registrar(con, "VENTA", cli, "001-001-0000001", "2026-03-02",
                             [Item("x", 11000, 1, 0.10)], condicion="CREDITO")
    # un huérfano viejo con el número destino (asiento ajeno, sin factura)
    aid = asientos.registrar(con, "2026-03-01", "viejo", [Linea("4300", debe=1000),
                                                         Linea("7000", haber=1000)])
    con.execute("INSERT INTO documento (tercero_id, sentido, numero, fecha, vencimiento, "
                "importe, asiento_id, asiento_auto) VALUES (?, 'COBRAR', '001-001-0000099', "
                "'2026-03-01', '2026-03-01', 1000, ?, 0)", (cli, aid))
    con.commit()
    with pytest.raises(Exception):
        facturas.editar(con, fid, tercero_id=cli, numero="001-001-0000099",
                        fecha="2026-03-02", condicion="CREDITO",
                        items=[{"descripcion": "x", "precio_unitario": 11000, "sku": "NOEXISTE"}])
    assert facturas.obtener(con, fid) is not None
    assert con.execute("SELECT COUNT(*) FROM documento").fetchone()[0] == 2


def test_cantidades_con_decimales_cuadran_al_guarani():
    """Regresión: base e IVA redondeados por separado sumaban 1 Gs más que el
    total con cantidades fraccionarias."""
    its = [Item("a", 1000, 2.5, 0.10), Item("b", 1007, 2.5, 0.05), Item("c", 1003, 2.5, 0)]
    t = facturas.calcular_totales(its, 0)
    assert (t["gravado_10"] + t["iva_10"] + t["gravado_5"] + t["iva_5"]
            + t["exento"] + t["exportacion"]) == t["total"]


def test_servicio_exterior_retiene_inr_al_pagar(con):
    """Manual Maestro v3, B3: sin banco/procesadora el pagador retiene el INR
    (4,5 % efectivo) y le paga al proveedor del exterior el neto."""
    from contabilidad import retenciones
    aws = terceros.crear(con, "PROVEEDOR", "AWS", es_exterior=True)
    fid = facturas.registrar(con, "COMPRA", aws, "AWS-INR", "2026-01-15",
                             [Item("Hosting", 1_000_000, 1, 0.10)],
                             subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=True,
                             retener_inr=True, condicion="CONTADO", cuenta="6280")
    f = facturas.obtener(con, fid)
    pago = con.execute("SELECT asiento_id FROM aplicacion WHERE documento_id = ?",
                       (f["documento_id"],)).fetchone()
    a = asientos.obtener(con, pago["asiento_id"])
    movs = {m["cuenta"]: (m["debe"], m["haber"]) for m in a["movimientos"]}
    assert movs["4000"] == (1_000_000, 0)          # se cancela todo lo adeudado
    assert movs["4753"] == (0, 45_000)             # INR retenido: 4,5 %
    assert movs["5720"] == (0, 955_000)            # al proveedor le llega el neto
    rets = con.execute("SELECT * FROM retencion WHERE tercero_id = ? AND tipo = 'RENTA'",
                       (aws,)).fetchall()
    assert len(rets) == 1 and rets[0]["importe"] == 45_000
    # a crédito no se puede retener al cargar: se retiene al pagar
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "COMPRA", aws, "AWS-INR2", "2026-01-16",
                           [Item("Hosting", 1_000_000, 1, 0.10)],
                           subtipo="SERVICIO_EXTERIOR", autoliquidar_iva=True,
                           retener_inr=True, condicion="CREDITO", cuenta="6280")
    # y solo para servicios del exterior
    local = terceros.crear(con, "PROVEEDOR", "Local SA")
    with pytest.raises(ErrorFactura):
        facturas.registrar(con, "COMPRA", local, "L-1", "2026-01-16",
                           [Item("Algo", 110_000, 1, 0.10)], retener_inr=True)
