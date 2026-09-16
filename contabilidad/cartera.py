"""Cuentas por cobrar y por pagar: documentos, cobros/pagos, vencimientos y aging.

Al registrar una factura o aplicar un cobro/pago se genera automáticamente el
asiento contable correspondiente (salvo que se pase ``generar_asiento=False`` o
un ``asiento_id`` propio).

Contabilización por defecto (importes con IVA):

    Factura de venta (COBRAR)         Factura de compra (PAGAR)
      (D) 4300 Clientes    total        (D) 6000 Compras        base
      (H) 70xx Ventas      base         (D) 4700 IVA soportado  iva
      (H) 4750 IVA reperc. iva          (H) 4000 Proveedores    total

    Cobro de cliente                   Pago a proveedor
      (D) 572/570 Tesorería importe     (D) 4000 Proveedores    importe
      (H) 4300 Clientes    importe      (H) 572/570 Tesorería   importe
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from . import asientos
from .asientos import Linea
from .db import auditar

SENTIDOS = {"COBRAR", "PAGAR"}

# cuenta de ingreso/gasto por defecto según el sentido del documento
CUENTA_RESULTADO = {"COBRAR": "7000", "PAGAR": "6000"}
# cuenta de IVA por defecto según el sentido
CUENTA_IVA = {"COBRAR": "4750", "PAGAR": "4700"}
# medio de cobro/pago -> cuenta de tesorería
CUENTA_TESORERIA = {
    "caja": "5700", "efectivo": "5700",
    "banco": "5720", "transferencia": "5720", "tarjeta": "5720", "domiciliacion": "5720",
}
TESORERIA_POR_DEFECTO = "5720"


class ErrorCartera(Exception):
    pass


def _tercero(con, tercero_id):
    t = con.execute("SELECT * FROM tercero WHERE id = ?", (tercero_id,)).fetchone()
    if t is None:
        raise ErrorCartera(f"Tercero {tercero_id} no existe")
    return t


def _cuenta_existe(con, codigo):
    return con.execute("SELECT 1 FROM cuenta WHERE codigo = ?", (codigo,)).fetchone() is not None


def registrar_documento(con: sqlite3.Connection, tercero_id: int, numero: str,
                        fecha: str, importe: float, sentido: str | None = None,
                        vencimiento: str | None = None, asiento_id: int | None = None,
                        *, base: float | None = None, iva: float | None = None,
                        cuenta_resultado: str | None = None, cuenta_iva: str | None = None,
                        concepto: str | None = None, generar_asiento: bool = True,
                        usuario: str = "sistema", commit: bool = True) -> int:
    t = _tercero(con, tercero_id)
    sentido = (sentido or ("COBRAR" if t["tipo"] == "CLIENTE" else "PAGAR")).upper()
    if sentido not in SENTIDOS:
        raise ErrorCartera(f"Sentido inválido: {sentido}")
    if importe <= 0:
        raise ErrorCartera("El importe debe ser positivo")
    try:
        date.fromisoformat(fecha)
    except ValueError as e:
        raise ErrorCartera(f"Fecha inválida: {fecha}") from e
    if vencimiento is None:
        vencimiento = (date.fromisoformat(fecha) + timedelta(days=t["dias_pago"])).isoformat()

    # --- desglose base / IVA ---
    iva = round(iva, 2) if iva is not None else None
    if base is not None and iva is not None:
        if abs(round(base + iva, 2) - round(importe, 2)) > 0.005:
            raise ErrorCartera(f"base ({base}) + iva ({iva}) ≠ importe ({importe})")
        base = round(base, 2)
    elif iva is not None:
        base = round(importe - iva, 2)
    else:
        base = round(base if base is not None else importe, 2)
        iva = round(importe - base, 2)

    # Documento + asiento automático entran juntos en UNA transacción: si el
    # INSERT falla (p. ej. número duplicado), el asiento recién creado no
    # queda huérfano comiteado en el mayor. Antes, _asiento_factura() lo
    # comiteaba de una (ignoraba el `commit` del llamador) y esta función no
    # tenía ningún rollback propio.
    auto = False
    try:
        if asiento_id is None and generar_asiento:
            asiento_id = _asiento_factura(
                con, t, sentido, numero, fecha, round(importe, 2), base, iva,
                cuenta_resultado or CUENTA_RESULTADO[sentido],
                cuenta_iva or CUENTA_IVA[sentido],
                concepto or f"Factura {numero} - {t['nombre']}", usuario, commit=False,
            )
            auto = True

        try:
            cur = con.execute(
                "INSERT INTO documento (tercero_id, sentido, numero, fecha, vencimiento, "
                "importe, asiento_id, asiento_auto) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (tercero_id, sentido, numero, fecha, vencimiento, round(importe, 2),
                 asiento_id, int(auto)),
            )
        except Exception as e:  # noqa: BLE001
            txt = str(e).lower()
            if "ix_doc_num" in txt or ("unique" in txt and "numero" in txt) or "duplicate" in txt:
                raise ErrorCartera(
                    f"Ya existe una factura N° {numero} para {t['nombre']}. "
                    "Si es la misma factura ya está cargada; si es otra, revisá el número."
                ) from e
            if type(e).__name__ in ("IntegrityError", "OperationalError", "DataError") or isinstance(e, sqlite3.IntegrityError):
                raise ErrorCartera(f"Documento inválido: {e}") from e
            raise
        auditar(con, "registrar", "documento", cur.lastrowid,
                f"{sentido} {numero} {importe} asiento={asiento_id}", usuario)
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    return cur.lastrowid


def _asiento_factura(con, t, sentido, numero, fecha, total, base, iva,
                     cuenta_resultado, cuenta_iva, concepto, usuario, commit: bool = True) -> int:
    for c in (t["cuenta"], cuenta_resultado, *( [cuenta_iva] if iva else [] )):
        if not _cuenta_existe(con, c):
            raise ErrorCartera(f"La cuenta {c} no existe (necesaria para el asiento automático)")
    if sentido == "COBRAR":
        lineas = [Linea(t["cuenta"], debe=total, detalle=f"Cliente {t['nombre']}"),
                  Linea(cuenta_resultado, haber=base)]
        if iva:
            lineas.append(Linea(cuenta_iva, haber=iva, detalle="IVA repercutido"))
    else:
        lineas = [Linea(cuenta_resultado, debe=base)]
        if iva:
            lineas.append(Linea(cuenta_iva, debe=iva, detalle="IVA soportado"))
        lineas.append(Linea(t["cuenta"], haber=total, detalle=f"Proveedor {t['nombre']}"))
    return asientos.registrar(con, fecha, concepto, lineas, referencia=numero,
                              usuario=usuario, commit=commit)


def _pendiente(con, documento_id) -> tuple[sqlite3.Row, float]:
    d = con.execute("SELECT * FROM documento WHERE id = ?", (documento_id,)).fetchone()
    if d is None:
        raise ErrorCartera(f"Documento {documento_id} no existe")
    aplicado = con.execute(
        "SELECT COALESCE(SUM(importe), 0) AS s FROM aplicacion WHERE documento_id = ?",
        (documento_id,),
    ).fetchone()["s"]
    return d, round(d["importe"] - aplicado, 2)


def aplicar(con: sqlite3.Connection, documento_id: int, importe: float, fecha: str,
            medio: str | None = None, asiento_id: int | None = None,
            nota: str | None = None, *, cuenta_tesoreria: str | None = None,
            retencion_iva: float = 0.0, retencion_renta: float = 0.0,
            ret_numero: str | None = None, ret_timbrado: str | None = None,
            generar_asiento: bool = True, usuario: str = "sistema",
            commit: bool = True) -> int:
    d, pendiente = _pendiente(con, documento_id)
    if d["estado"] == "ANULADO":
        raise ErrorCartera("El documento está anulado")
    if importe <= 0:
        raise ErrorCartera("El importe debe ser positivo")
    if importe > pendiente + 0.005:
        raise ErrorCartera(f"Importe {importe:.2f} mayor que el pendiente {pendiente:.2f}")
    importe = round(importe, 2)
    t = _tercero(con, d["tercero_id"])
    ret_iva = round(retencion_iva or 0.0, 2)
    ret_renta = round(retencion_renta or 0.0, 2)
    ret_total = round(ret_iva + ret_renta, 2)
    if ret_total >= importe:
        raise ErrorCartera("Las retenciones no pueden alcanzar o superar el importe aplicado")

    if ret_total > 0 and asiento_id is None and not generar_asiento:
        # una retención siempre afecta una cuenta real (4770/4752/...); sin
        # asiento propio ni uno provisto, quedaría con asiento_id=NULL — una
        # retención "fantasma" que el Formulario 120/libro de retenciones sí
        # cuenta pero que el mayor contable nunca refleja
        raise ErrorCartera(
            "No se puede aplicar una retención sin generar (o recibir) un asiento: "
            "pasá generar_asiento=True (default) o un asiento_id propio que ya "
            "incluya las líneas de la retención")

    auto = False
    try:
        if asiento_id is None and generar_asiento:
            tes = cuenta_tesoreria or CUENTA_TESORERIA.get((medio or "").lower(), TESORERIA_POR_DEFECTO)
            neto = round(importe - ret_total, 2)
            ctas = [tes, t["cuenta"]]
            if ret_iva:
                ctas.append("4770" if d["sentido"] == "COBRAR" else "4752")
            if ret_renta:
                ctas.append("4771" if d["sentido"] == "COBRAR" else "4753")
            for c in ctas:
                if not _cuenta_existe(con, c):
                    raise ErrorCartera(f"La cuenta {c} no existe (necesaria para el asiento automático)")
            if d["sentido"] == "COBRAR":
                lineas = [Linea(tes, debe=neto)]
                if ret_iva:
                    lineas.append(Linea("4770", debe=ret_iva, detalle="Retención de IVA sufrida"))
                if ret_renta:
                    lineas.append(Linea("4771", debe=ret_renta, detalle="Retención de renta sufrida"))
                lineas.append(Linea(t["cuenta"], haber=importe))
                concepto = f"Cobro {d['numero']} - {t['nombre']}"
            else:
                lineas = [Linea(t["cuenta"], debe=importe)]
                if ret_iva:
                    lineas.append(Linea("4752", haber=ret_iva, detalle="Retención de IVA practicada"))
                if ret_renta:
                    lineas.append(Linea("4753", haber=ret_renta, detalle="Retención de renta practicada"))
                lineas.append(Linea(tes, haber=neto))
                concepto = f"Pago {d['numero']} - {t['nombre']}"
            asiento_id = asientos.registrar(con, fecha, concepto, lineas,
                                            referencia=d["numero"], usuario=usuario,
                                            commit=False)
            auto = True

        cur = con.execute(
            "INSERT INTO aplicacion (documento_id, fecha, importe, medio, asiento_id, asiento_auto, nota) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (documento_id, fecha, importe, medio, asiento_id, int(auto), nota),
        )
        aplicacion_id = cur.lastrowid
        if ret_total > 0:
            from . import retenciones
            # commit=False siempre acá adentro (no el `commit` del llamador):
            # antes, con el commit=True default de aplicar(), esto comiteaba
            # a mitad de camino, antes del UPDATE documento de abajo — si algo
            # fallaba después, quedaban asiento+retención comiteados pero el
            # documento sin actualizar su estado
            retenciones.registrar(
                con, "SUFRIDA" if d["sentido"] == "COBRAR" else "PRACTICADA",
                d["tercero_id"], fecha, ret_iva=ret_iva, ret_renta=ret_renta, base=importe,
                numero=ret_numero, timbrado=ret_timbrado, documento_id=documento_id,
                aplicacion_id=aplicacion_id, asiento_id=asiento_id, generar_asiento=False,
                usuario=usuario, commit=False)
        nuevo_pendiente = round(pendiente - importe, 2)
        estado = "SALDADO" if nuevo_pendiente <= 0.005 else "PARCIAL"
        con.execute("UPDATE documento SET estado = ? WHERE id = ?", (estado, documento_id))
        auditar(con, "aplicar", "documento", documento_id,
                f"{importe} -> {estado} asiento={asiento_id}", usuario)
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    return aplicacion_id


def anular_aplicacion(con: sqlite3.Connection, aplicacion_id: int,
                      fecha_anulacion: str | None = None, usuario: str = "sistema",
                      *, commit: bool = True) -> int:
    """Revierte un cobro/pago ya aplicado: anula su asiento (si lo generó el
    sistema), da de baja las retenciones que se cargaron junto con él, borra la
    aplicación y recalcula el estado del documento. Devuelve el `documento_id`.

    Es la vía para deshacer una aplicación cargada por error (monto, fecha o
    documento equivocado); antes había que tocar la base a mano. El documento
    vuelve a PENDIENTE/PARCIAL según lo que quede aplicado.
    """
    a = con.execute("SELECT * FROM aplicacion WHERE id = ?", (aplicacion_id,)).fetchone()
    if a is None:
        raise ErrorCartera(f"La aplicación {aplicacion_id} no existe")
    d = con.execute("SELECT * FROM documento WHERE id = ?", (a["documento_id"],)).fetchone()
    fecha_anulacion = fecha_anulacion or date.today().isoformat()
    try:
        # Las retenciones cargadas con este cobro/pago comparten SU asiento
        # (asiento_auto=0): se marcan anuladas y se les suelta el FK a la
        # aplicación (que se borra abajo) — el asiento lo revierte el paso
        # siguiente. La fila queda para el historial.
        for r in con.execute(
                "SELECT id FROM retencion WHERE aplicacion_id = ? AND estado = 'REGISTRADA'",
                (aplicacion_id,)).fetchall():
            con.execute(
                "UPDATE retencion SET estado = 'ANULADA', aplicacion_id = NULL WHERE id = ?",
                (r["id"],))
            auditar(con, "anular", "retencion", r["id"],
                    f"por anular aplicación {aplicacion_id}", usuario)

        if a["asiento_auto"] and a["asiento_id"]:
            asientos.anular(con, a["asiento_id"], fecha_anulacion, usuario=usuario, commit=False)

        con.execute("DELETE FROM aplicacion WHERE id = ?", (aplicacion_id,))

        aplicado = con.execute(
            "SELECT COALESCE(SUM(importe), 0) AS s FROM aplicacion WHERE documento_id = ?",
            (a["documento_id"],)).fetchone()["s"]
        if d["estado"] != "ANULADO":
            nuevo = ("PENDIENTE" if aplicado <= 0.005
                     else "SALDADO" if aplicado >= d["importe"] - 0.005
                     else "PARCIAL")
            con.execute("UPDATE documento SET estado = ? WHERE id = ?",
                        (nuevo, a["documento_id"]))
        auditar(con, "anular_aplicacion", "documento", a["documento_id"],
                f"aplicación {aplicacion_id} ({a['importe']})", usuario)
        if commit:
            con.commit()
    except asientos.ErrorAsiento as e:
        if commit:
            con.rollback()
        raise ErrorCartera(f"No se pudo anular el asiento del cobro/pago: {e}") from e
    except Exception:
        if commit:
            con.rollback()
        raise
    return a["documento_id"]


def anular_documento(con: sqlite3.Connection, documento_id: int,
                     fecha_anulacion: str | None = None, usuario: str = "sistema") -> None:
    d, _ = _pendiente(con, documento_id)
    if con.execute("SELECT 1 FROM aplicacion WHERE documento_id = ?", (documento_id,)).fetchone():
        raise ErrorCartera("No se puede anular: tiene cobros/pagos aplicados")
    try:
        if d["asiento_auto"] and d["asiento_id"]:
            asientos.anular(con, d["asiento_id"], fecha_anulacion, usuario=usuario, commit=False)
        con.execute("UPDATE documento SET estado = 'ANULADO' WHERE id = ?", (documento_id,))
        auditar(con, "anular", "documento", documento_id, d["numero"], usuario)
        con.commit()
    except asientos.ErrorAsiento as e:
        con.rollback()
        raise ErrorCartera(f"No se pudo anular el asiento asociado: {e}") from e
    except Exception:
        con.rollback()
        raise


def detalle(con: sqlite3.Connection, documento_id: int) -> dict:
    """El documento + sus cobros/pagos aplicados (con id, para poder anular uno)."""
    d = con.execute(
        "SELECT d.*, t.nombre AS tercero FROM documento d "
        "JOIN tercero t ON t.id = d.tercero_id WHERE d.id = ?", (documento_id,)).fetchone()
    if d is None:
        raise ErrorCartera(f"Documento {documento_id} no existe")
    aplic = [dict(r) for r in con.execute(
        "SELECT id, fecha, importe, medio, nota, asiento_id, asiento_auto "
        "FROM aplicacion WHERE documento_id = ? ORDER BY fecha, id", (documento_id,))]
    aplicado = round(sum(a["importe"] for a in aplic), 2)
    r = dict(d)
    r["aplicaciones"] = aplic
    r["aplicado"] = aplicado
    r["pendiente"] = round(d["importe"] - aplicado, 2)
    return r


def pendientes(con: sqlite3.Connection, sentido: str | None = None,
               a_fecha: str | None = None) -> list[dict]:
    hoy = a_fecha or date.today().isoformat()
    sql = (
        "SELECT d.id, d.numero, d.sentido, d.fecha, d.vencimiento, d.importe, d.estado, "
        "t.id AS tercero_id, t.nombre AS tercero, "
        "d.importe - COALESCE((SELECT SUM(importe) FROM aplicacion WHERE documento_id = d.id), 0) AS pendiente, "
        "CAST(julianday(?) - julianday(d.vencimiento) AS INTEGER) AS dias_vencido "
        "FROM documento d JOIN tercero t ON t.id = d.tercero_id "
        "WHERE d.estado IN ('PENDIENTE','PARCIAL')"
    )
    params: list = [hoy]
    if sentido:
        sql += " AND d.sentido = ?"
        params.append(sentido.upper())
    sql += " ORDER BY d.vencimiento, d.id"
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def vencidos(con: sqlite3.Connection, sentido: str | None = None,
             a_fecha: str | None = None, dias_aviso: int = 0) -> list[dict]:
    """Documentos vencidos o que vencen dentro de `dias_aviso` días."""
    umbral = -dias_aviso
    return [p for p in pendientes(con, sentido, a_fecha) if p["dias_vencido"] >= umbral]


TRAMOS = [(30, "1-30"), (60, "31-60"), (90, "61-90"), (10**9, "+90")]


def aging(con: sqlite3.Connection, sentido: str, a_fecha: str | None = None) -> dict:
    """Antigüedad de saldos por tercero."""
    filas = pendientes(con, sentido, a_fecha)
    por_tercero: dict[int, dict] = {}
    for p in filas:
        d = por_tercero.setdefault(p["tercero_id"], {
            "tercero_id": p["tercero_id"], "tercero": p["tercero"],
            "Al corriente": 0.0, "1-30": 0.0, "31-60": 0.0, "61-90": 0.0, "+90": 0.0,
            "total": 0.0,
        })
        dv = p["dias_vencido"]
        etiqueta = next(e for lim, e in TRAMOS if dv <= lim) if dv > 0 else "Al corriente"
        d[etiqueta] = round(d[etiqueta] + p["pendiente"], 2)
        d["total"] = round(d["total"] + p["pendiente"], 2)
    tot = {"Al corriente": 0.0, "1-30": 0.0, "31-60": 0.0, "61-90": 0.0, "+90": 0.0, "total": 0.0}
    for d in por_tercero.values():
        for k in tot:
            tot[k] = round(tot[k] + d[k], 2)
    return {"sentido": sentido.upper(), "fecha": a_fecha or date.today().isoformat(),
            "filas": list(por_tercero.values()), "totales": tot}
