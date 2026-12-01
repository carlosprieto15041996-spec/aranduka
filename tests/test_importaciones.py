import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from contabilidad import asientos, importaciones, terceros
from contabilidad.importaciones import ErrorImportacion


def test_registrar_despacho_asiento_cuadra(con):
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor de China", es_exterior=True)
    fid = importaciones.registrar_despacho(
        con, prov, "DI-2026-001", "2026-02-10",
        base_imponible_iva=10_000_000, iva_pagado=1_000_000, iva_tasa=0.10,
        valor_cif=9_000_000, aranceles=800_000, tasas_aduaneras=200_000,
        aduana="Ciudad del Este", cuenta_bien="6000")
    d = importaciones.obtener(con, fid)
    assert d["despacho"]["numero_di"] == "DI-2026-001"
    assert d["gravado_10"] == 10_000_000 and d["iva_10"] == 1_000_000
    assert d["subtipo"] == "IMPORTACION"
    a = asientos.obtener(con, d["asiento_id"])
    td = round(sum(m["debe"] for m in a["movimientos"]), 2)
    th = round(sum(m["haber"] for m in a["movimientos"]), 2)
    assert td == th == 11_000_000


def test_registrar_despacho_rechaza_iva_que_no_coincide(con):
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor de China", es_exterior=True)
    with pytest.raises(ErrorImportacion):
        importaciones.registrar_despacho(
            con, prov, "DI-2026-002", "2026-02-10",
            base_imponible_iva=10_000_000, iva_pagado=1_500_000,   # debería ser ~1.000.000
            iva_tasa=0.10, cuenta_bien="6000")


def test_listar_y_anular(con):
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor de China", es_exterior=True)
    fid = importaciones.registrar_despacho(
        con, prov, "DI-2026-003", "2026-02-15",
        base_imponible_iva=5_000_000, iva_pagado=500_000, cuenta_bien="6000")
    lst = importaciones.listar(con, desde="2026-02-01", hasta="2026-02-28")
    assert len(lst) == 1 and lst[0]["numero_di"] == "DI-2026-003"
    assert importaciones.listar(con, desde="2026-03-01") == []

    importaciones.anular(con, fid)
    assert importaciones.obtener(con, fid)["estado"] == "ANULADA"


def test_obtener_sin_despacho_falla(con):
    from contabilidad import facturas
    from contabilidad.facturas import Item
    cli = terceros.crear(con, "CLIENTE", "Cliente A")
    fid = facturas.registrar(con, "VENTA", cli, "F1", "2026-01-01",
                             [Item("x", 100_000, 1, 0.10)], condicion="CONTADO")
    with pytest.raises(ErrorImportacion):
        importaciones.obtener(con, fid)


def test_base_iva_importacion_se_calcula_desde_el_cif(con):
    """Manual Maestro v3, B5: CIF + arancel + otros tributos; +30 % casual."""
    assert importaciones.base_iva_importacion(9_000_000, 800_000, 200_000) == 10_000_000
    assert importaciones.base_iva_importacion(9_000_000, 800_000, 200_000,
                                              importador_casual=True) == 13_000_000
    prov = terceros.crear(con, "PROVEEDOR", "Proveedor de Miami", es_exterior=True)
    fid = importaciones.registrar_despacho(
        con, prov, "DI-2026-009", "2026-02-10", iva_pagado=1_300_000,
        valor_cif=9_000_000, aranceles=800_000, tasas_aduaneras=200_000,
        importador_casual=True, cuenta_bien="6000")
    assert importaciones.obtener(con, fid)["gravado_10"] == 13_000_000
    with pytest.raises(ErrorImportacion):           # ni base ni CIF
        importaciones.registrar_despacho(con, prov, "DI-X", "2026-02-10", iva_pagado=1,
                                         cuenta_bien="6000")
