"""Facturas en dólares y número de factura tomado del CDC (casos reales de
dic-2026: KuDE de cartones en USD con una remisión asociada)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import ocr

# Lo que devuelve la IA para el KuDE en USD (montos con coma decimal, y el
# número de la REMISIÓN asociada en vez del de la factura).
USD = {
    "ruc_emisor": "80001883-4", "nombre_emisor": "Cartones Yaguarete S.A.",
    "ruc_receptor": "80110785-7", "timbrado": "15705670",
    "numero": "006-017-0028996", "fecha": "29/11/2026", "condicion": "Crédito",
    "cdc": "0180 0018 8340 0601 7002 8055 2202 6112 9195 1084 0781",
    "moneda": "USD", "tipo_cambio": "6388,65",
    "items": [
        {"descripcion": "CAJA PARA TOALLAS 400X280X160", "cantidad": "1560.0",
         "precio_unitario": "0,4455", "importe": "694,9800", "iva_tasa": 0.1},
        {"descripcion": "CAJA PARA TOALLAS 510X380X210", "cantidad": "9360.0",
         "precio_unitario": "0,7810", "importe": "7.310,1600", "iva_tasa": 0.1},
    ],
    "gravado_10": "8.005,14", "iva_10": "727,74", "total": "8.005,14", "confianza": 0.9,
}


def test_factura_en_dolares_se_pasa_a_guaranies():
    c = ocr._normalizar_vision(dict(USD))
    total = round(8005.14 * 6388.65)
    assert c["total"] == total                                  # 51.142.038 Gs.
    assert c["iva_10"] == round(727.74 * 6388.65)
    assert c["gravado_10"] + c["iva_10"] == total
    suma = sum(i["cantidad"] * i["precio_unitario"] for i in c["items"])
    assert abs(suma - total) < 5
    assert c["moneda"] == "USD" and c["total_moneda"] == 8005.14
    assert any("USD" in a and "6.388,65" in a for a in c["revisar"])


def test_el_cdc_manda_sobre_el_numero_leido():
    c = ocr._normalizar_vision(dict(USD))
    assert c["cdc"] == "01800018834006017002805522026112919510840781"
    assert c["numero"] == "006-017-0028055"                     # no el de la remisión
    assert c["ruc_emisor"] == "80001883-4" and c["fecha"] == "2026-11-29"
    assert any("0028996" in a and "CDC" in a for a in c["revisar"])


def test_dolares_sin_tipo_de_cambio_queda_dudosa():
    d = dict(USD, tipo_cambio=None)
    c = ocr._normalizar_vision(d)
    assert c["monto_dudoso"] and c["confianza"] <= 0.4
    assert any("tipo de cambio" in a for a in c["revisar"])


def test_guaranies_sin_cambios():
    d = {"numero": "001-001-0042303", "moneda": "Guarani", "total": "53.989.200",
         "iva_10": "4.908.109", "gravado_10": "53.989.200",
         "cdc": "01800013123001001004230322026113010401051904",
         "items": [{"descripcion": "BOLSA", "cantidad": "4800", "precio_unitario": "1.404",
                    "importe": "6.739.200", "iva_tasa": 0.1},
                   {"descripcion": "BOLSA 2", "cantidad": "15000", "precio_unitario": "2.100",
                    "importe": "31.500.000", "iva_tasa": 0.1},
                   {"descripcion": "BOLSA 3", "cantidad": "7000", "precio_unitario": "2.250",
                    "importe": "15.750.000", "iva_tasa": 0.1}], "confianza": 0.95}
    c = ocr._normalizar_vision(d)
    assert c["total"] == 53_989_200 and c["iva_10"] == 4_908_109
    assert "moneda" not in c and c["numero"] == "001-001-0042303"
    assert c["ruc_emisor"] == "80001312-3" and c["fecha"] == "2026-11-30"
