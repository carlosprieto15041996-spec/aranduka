"""Activos fijos (bienes de uso) y depreciación lineal.

    alta_activo()        registra el bien (opcionalmente con su asiento de compra)
    depreciar_periodo()  genera la depreciación de todos los bienes para un mes
    baja_activo()        da de baja el bien y reconoce el resultado
    libro_activos()      valor de origen, depreciación acumulada y valor neto

Depreciación lineal:  cuota mensual = (valor_alta - valor_residual) / vida_util_meses
Asiento:  (D) 6800 Depreciación   (H) 2800 Depreciación acumulada
"""
from __future__ import annotations

import calendar
import sqlite3
from datetime import date

from . import asientos, config
from .asientos import Linea
from .db import auditar


class ErrorActivo(Exception):
    pass


def _g(con, x):
    return round(x, config.get_int(con, "moneda_decimales", 2))


def _meses(desde: str, hasta: str) -> int:
    d, h = date.fromisoformat(desde), date.fromisoformat(hasta)
    return (h.year - d.year) * 12 + (h.month - d.month)


def alta_activo(con: sqlite3.Connection, nombre: str, fecha_alta: str, valor_alta: float,
                vida_util_meses: int, *, categoria: str | None = None,
                valor_residual: float = 0, cuenta_activo: str = "2170",
                cuenta_dep_acum: str = "2800", cuenta_gasto: str = "6800",
                centro_costo: str | None = None, contrapartida: str | None = None,
                generar_asiento: bool = False, usuario: str = "sistema") -> int:
    if valor_alta <= 0 or vida_util_meses <= 0:
        raise ErrorActivo("Valor y vida útil deben ser positivos")
    if valor_residual < 0 or valor_residual >= valor_alta:
        raise ErrorActivo("El valor residual debe ser menor al valor de alta")
    for c in (cuenta_activo, cuenta_dep_acum, cuenta_gasto):
        if con.execute("SELECT 1 FROM cuenta WHERE codigo = ?", (c,)).fetchone() is None:
            raise ErrorActivo(f"La cuenta {c} no existe")
    cur = con.execute(
        "INSERT INTO activo_fijo (nombre, categoria, fecha_alta, valor_alta, valor_residual, "
        "vida_util_meses, cuenta_activo, cuenta_dep_acum, cuenta_gasto, centro_costo) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (nombre, categoria, fecha_alta, valor_alta, valor_residual, vida_util_meses,
         cuenta_activo, cuenta_dep_acum, cuenta_gasto, centro_costo),
    )
    aid = cur.lastrowid
    try:
        if generar_asiento and contrapartida:
            asiento_id = asientos.registrar(
                con, fecha_alta, f"Alta de activo fijo: {nombre}",
                [Linea(cuenta_activo, debe=valor_alta, centro=centro_costo),
                 Linea(contrapartida, haber=valor_alta)],
                referencia=f"AF-{aid}", usuario=usuario, commit=False)
            auditar(con, "alta", "activo_fijo", aid, f"asiento {asiento_id}", usuario)
        else:
            auditar(con, "alta", "activo_fijo", aid, nombre, usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return aid


def cuota_mensual(activo: sqlite3.Row) -> float:
    return (activo["valor_alta"] - activo["valor_residual"]) / activo["vida_util_meses"]


def _acumulado(con, activo_id) -> float:
    r = con.execute("SELECT COALESCE(SUM(importe), 0) AS s FROM depreciacion WHERE activo_fijo_id = ?",
                    (activo_id,)).fetchone()
    return round(r["s"], 2)


def depreciar_periodo(con: sqlite3.Connection, anio: int, mes: int,
                      fecha: str | None = None, usuario: str = "sistema") -> dict:
    """Genera la depreciación de todos los bienes activos para el período AAAA-MM."""
    periodo = f"{anio:04d}-{mes:02d}"
    fin_periodo = f"{periodo}-28"
    fecha = fecha or f"{periodo}-28"

    activos = con.execute(
        "SELECT * FROM activo_fijo WHERE estado = 'ALTA' AND fecha_alta <= ?", (fin_periodo,),
    ).fetchall()

    lineas: list[Linea] = []
    detalle = []
    for a in activos:
        if con.execute("SELECT 1 FROM depreciacion WHERE activo_fijo_id = ? AND periodo = ?",
                       (a["id"], periodo)).fetchone():
            continue
        # meses ya depreciados + 1 no puede superar la vida útil
        meses_dep = con.execute("SELECT COUNT(*) AS n FROM depreciacion WHERE activo_fijo_id = ?",
                                (a["id"],)).fetchone()["n"]
        if meses_dep >= a["vida_util_meses"] or _meses(a["fecha_alta"], fin_periodo) < 0:
            continue
        depreciable = a["valor_alta"] - a["valor_residual"]
        restante = depreciable - _acumulado(con, a["id"])
        if meses_dep + 1 >= a["vida_util_meses"]:
            # última cuota: asienta el resto exacto en vez de la cuota teórica
            # sin redondear, para que la acumulada llegue siempre EXACTO al
            # importe depreciable (si no, redondear la misma cuota sin
            # redondear en cada período dejaba un resto de centavos sin
            # depreciar para siempre cuando vida_util_meses no lo divide
            # exacto).
            cuota = _g(con, restante)
        else:
            cuota = _g(con, min(cuota_mensual(a), restante))
        if cuota <= 0:
            continue
        acumulado = round(_acumulado(con, a["id"]) + cuota, 2)
        cur = con.execute(
            "INSERT INTO depreciacion (activo_fijo_id, periodo, importe, acumulado) "
            "VALUES (?, ?, ?, ?)", (a["id"], periodo, cuota, acumulado),
        )
        lineas.append(Linea(a["cuenta_gasto"], debe=cuota, centro=a["centro_costo"],
                            detalle=a["nombre"]))
        lineas.append(Linea(a["cuenta_dep_acum"], haber=cuota, detalle=a["nombre"]))
        detalle.append({"activo_fijo_id": a["id"], "nombre": a["nombre"],
                        "depreciacion_id": cur.lastrowid, "cuota": cuota})

    asiento_id = None
    try:
        if lineas:
            asiento_id = asientos.registrar(
                con, fecha, f"Depreciación de bienes de uso {periodo}",
                lineas, referencia=f"DEP-{periodo}", usuario=usuario, commit=False)
            con.execute("UPDATE depreciacion SET asiento_id = ? WHERE periodo = ? AND asiento_id IS NULL",
                        (asiento_id, periodo))
        auditar(con, "depreciar", "periodo", periodo, f"{len(detalle)} bienes asiento={asiento_id}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"periodo": periodo, "asiento_id": asiento_id, "bienes": detalle,
            "total": round(sum(d["cuota"] for d in detalle), 2)}


def baja_activo(con: sqlite3.Connection, activo_id: int, fecha: str, *,
                valor_venta: float = 0, cuenta_cobro: str = "5720",
                usuario: str = "sistema") -> dict:
    a = con.execute("SELECT * FROM activo_fijo WHERE id = ?", (activo_id,)).fetchone()
    if a is None:
        raise ErrorActivo(f"Activo {activo_id} no existe")
    if a["estado"] == "BAJA":
        raise ErrorActivo("El activo ya está dado de baja")

    # Depreciación parcial del período corriente: si depreciar_periodo() todavía
    # no corrió para el mes de la baja, la fracción de mes transcurrida hasta
    # `fecha` se pierde para siempre (el activo pasa a BAJA y depreciar_periodo
    # ya no lo vuelve a tocar). Se devenga acá, prorrateada por día.
    periodo = fecha[:7]
    depreciable = a["valor_alta"] - a["valor_residual"]
    acumulado_previo = _acumulado(con, activo_id)
    meses_dep = con.execute("SELECT COUNT(*) AS n FROM depreciacion WHERE activo_fijo_id = ?",
                            (activo_id,)).fetchone()["n"]
    ya_del_periodo = con.execute(
        "SELECT 1 FROM depreciacion WHERE activo_fijo_id = ? AND periodo = ?",
        (activo_id, periodo)).fetchone()
    dep_extra = 0.0
    if not ya_del_periodo and meses_dep < a["vida_util_meses"] and acumulado_previo < depreciable - 0.005:
        d = date.fromisoformat(fecha)
        dias_mes = calendar.monthrange(d.year, d.month)[1]
        cuota_teorica = min(cuota_mensual(a), depreciable - acumulado_previo)
        dep_extra = _g(con, cuota_teorica * d.day / dias_mes)

    dep = round(acumulado_previo + dep_extra, 2)
    neto = round(a["valor_alta"] - dep, 2)
    resultado = round(valor_venta - neto, 2)

    lineas = []
    if dep_extra:
        lineas.append(Linea(a["cuenta_gasto"], debe=dep_extra, centro=a["centro_costo"],
                            detalle=f"Depreciación parcial (baja) {a['nombre']}"))
        lineas.append(Linea(a["cuenta_dep_acum"], haber=dep_extra, detalle=a["nombre"]))
    lineas.append(Linea(a["cuenta_dep_acum"], debe=dep, detalle=a["nombre"]))
    if valor_venta:
        lineas.append(Linea(cuenta_cobro, debe=valor_venta))
    if resultado > 0:      # beneficio en la venta
        lineas.append(Linea("7690", haber=resultado, detalle=f"Beneficio baja {a['nombre']}"))
    elif resultado < 0:    # pérdida
        lineas.append(Linea("6800", debe=-resultado, detalle=f"Pérdida baja {a['nombre']}",
                            centro=a["centro_costo"]))
    lineas.append(Linea(a["cuenta_activo"], haber=a["valor_alta"], detalle=a["nombre"]))

    try:
        asiento_id = asientos.registrar(con, fecha, f"Baja de activo fijo: {a['nombre']}",
                                        lineas, referencia=f"AF-BAJA-{activo_id}", usuario=usuario,
                                        commit=False)
        if dep_extra:
            con.execute(
                "INSERT INTO depreciacion (activo_fijo_id, periodo, importe, acumulado, asiento_id) "
                "VALUES (?, ?, ?, ?, ?)", (activo_id, periodo, dep_extra, dep, asiento_id))
        con.execute("UPDATE activo_fijo SET estado = 'BAJA', fecha_baja = ? WHERE id = ?",
                    (fecha, activo_id))
        auditar(con, "baja", "activo_fijo", activo_id, f"neto={neto} resultado={resultado}", usuario)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"activo_id": activo_id, "valor_neto": neto, "valor_venta": valor_venta,
            "resultado": resultado, "asiento_id": asiento_id}


def libro_activos(con: sqlite3.Connection, a_fecha: str | None = None) -> dict:
    tope = a_fecha or date.today().isoformat()
    filas = []
    tot_origen = tot_dep = tot_neto = 0.0
    for a in con.execute("SELECT * FROM activo_fijo ORDER BY id"):
        dep = con.execute(
            "SELECT COALESCE(SUM(importe), 0) AS s FROM depreciacion "
            "WHERE activo_fijo_id = ? AND periodo <= ?", (a["id"], tope[:7]),
        ).fetchone()["s"]
        neto = round(a["valor_alta"] - dep, 2)
        filas.append({"id": a["id"], "nombre": a["nombre"], "categoria": a["categoria"],
                      "fecha_alta": a["fecha_alta"], "estado": a["estado"],
                      "valor_origen": round(a["valor_alta"], 2),
                      "depreciacion_acumulada": round(dep, 2), "valor_neto": neto})
        if a["estado"] == "ALTA":
            tot_origen += a["valor_alta"]
            tot_dep += dep
            tot_neto += neto
    return {"fecha": tope, "activos": filas,
            "total_origen": round(tot_origen, 2),
            "total_depreciacion": round(tot_dep, 2),
            "total_neto": round(tot_neto, 2)}
