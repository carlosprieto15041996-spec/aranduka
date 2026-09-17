"""Importaciones de bienes: el IVA se paga en la Aduana (Despacho de
Importación), no lo factura el proveedor extranjero — a diferencia de una
compra local, acá no hay comprobante del proveedor con IVA discriminado.

Envuelve `facturas.registrar`/`anular` (subtipo='IMPORTACION'); el detalle
aduanero (nº de despacho, CIF, aranceles, IVA pagado) vive aparte, en
`despacho_importacion`, satélite 1-a-1 de la factura.

**Fuera de alcance / dudoso** (ver `contabilidad/vencimientos.py` y
[[aranduka-fiscal]]): la composición exacta de la base imponible del IVA de
importación (Ley 6380 art. 98 — CIF + aranceles + otras tasas, según el caso)
queda a cargo del contador; acá solo se valida que el IVA pagado declarado
coincida con `base_imponible_iva × iva_tasa` dentro de una tolerancia de
redondeo, para atajar errores de tipeo.
"""
from __future__ import annotations

import sqlite3


class ErrorImportacion(Exception):
    pass


def registrar_despacho(con: sqlite3.Connection, tercero_id: int, numero_di: str, fecha: str, *,
                        base_imponible_iva: float, iva_pagado: float, iva_tasa: float = 0.10,
                        valor_cif: float = 0.0, aranceles: float = 0.0, tasas_aduaneras: float = 0.0,
                        aduana: str | None = None, moneda_origen: str = "USD",
                        tipo_cambio: float | None = None, cuenta_bien: str,
                        condicion: str = "CONTADO", cuenta_tesoreria: str = "5720",
                        usuario: str = "sistema") -> int:
    from . import facturas as fact
    dec = fact._dec(con)
    # el iva_pagado real de la Aduana tiene que coincidir (con tolerancia de
    # redondeo) con base_imponible_iva × iva_tasa; si no, hay un error de tipeo
    esperado = round(base_imponible_iva * iva_tasa, dec)
    tolerancia = max(10 ** -dec, round(base_imponible_iva * 0.001, dec))
    if abs(esperado - round(iva_pagado, dec)) > tolerancia:
        raise ErrorImportacion(
            f"El IVA pagado ({iva_pagado}) no coincide con base_imponible_iva×tasa "
            f"({esperado}, tolerancia {tolerancia}); revisá los datos del despacho")
    # bruto se arma desde base_imponible_iva × (1+tasa), NO desde
    # base_imponible_iva + iva_pagado: fact.registrar() vuelve a partir este
    # bruto en base/IVA dividiendo por (1+tasa) (factura con IVA incluido), y
    # si iva_pagado difiere del IVA teórico dentro de la tolerancia ya validada
    # arriba (redondeo de Aduana), partir la suma literal introduce un segundo
    # desvío no controlado entre lo asentado y base_imponible_iva/iva_pagado
    # declarados. Con el bruto teórico, la partición reproduce esos valores
    # exactamente; la mínima diferencia de redondeo queda donde el propio
    # docstring del módulo dice que debe quedar: como margen de tolerancia ya
    # aceptado, no como un importe a asentar aparte.
    bruto = round(base_imponible_iva * (1 + iva_tasa), dec)
    item = fact.Item(descripcion=f"Importación — Despacho {numero_di}",
                     precio_unitario=bruto, cantidad=1, iva_tasa=iva_tasa)
    try:
        factura_id = fact.registrar(con, "COMPRA", tercero_id, numero_di, fecha, [item],
                                    condicion=condicion, cuenta=cuenta_bien,
                                    cuenta_tesoreria=cuenta_tesoreria,
                                    subtipo="IMPORTACION", usuario=usuario, commit=False)
        con.execute(
            "INSERT INTO despacho_importacion (factura_id, numero_di, fecha_despacho, aduana, "
            "moneda_origen, tipo_cambio, valor_cif, aranceles, tasas_aduaneras, "
            "base_imponible_iva, iva_tasa, iva_pagado) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (factura_id, numero_di, fecha, aduana, moneda_origen, tipo_cambio, valor_cif,
             aranceles, tasas_aduaneras, base_imponible_iva, iva_tasa, iva_pagado))
        con.commit()
    except Exception:
        con.rollback()
        raise
    return factura_id


def listar(con: sqlite3.Connection, desde: str | None = None, hasta: str | None = None) -> list[dict]:
    sql = ("SELECT f.id, f.numero, f.fecha, f.total, f.estado, d.numero_di, d.valor_cif, "
           "d.iva_pagado, t.nombre AS tercero FROM factura f "
           "JOIN despacho_importacion d ON d.factura_id = f.id "
           "JOIN tercero t ON t.id = f.tercero_id "
           "WHERE f.subtipo = 'IMPORTACION' AND f.estado = 'REGISTRADA'")
    params: list = []
    if desde:
        sql += " AND f.fecha >= ?"; params.append(desde)
    if hasta:
        sql += " AND f.fecha <= ?"; params.append(hasta)
    sql += " ORDER BY f.fecha"
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def obtener(con: sqlite3.Connection, factura_id: int) -> dict:
    from . import facturas as fact
    f = fact.obtener(con, factura_id)
    d = con.execute("SELECT * FROM despacho_importacion WHERE factura_id = ?", (factura_id,)).fetchone()
    if d is None:
        raise ErrorImportacion(f"La factura {factura_id} no tiene despacho de importación asociado")
    return {**f, "despacho": dict(d)}


def anular(con: sqlite3.Connection, factura_id: int, fecha: str | None = None,
           usuario: str = "sistema") -> None:
    """Anula la factura de importación (reusa facturas.anular sin duplicar su lógica)."""
    from . import facturas as fact
    fact.anular(con, factura_id, fecha, usuario=usuario)
