"""Retenciones de IVA y de renta a terceros (Paraguay).

Dos sentidos:

* **PRACTICADA** — la empresa, designada *agente de retención* por la SET, retiene al
  proveedor una parte del IVA (y opcionalmente de la renta) al pagarle, y le entrega un
  *comprobante de retención*. Ese importe se ingresa después a la SET.
  Asiento: D proveedor / H `4752` ret. IVA a pagar / H `4753` ret. renta a pagar.
* **SUFRIDA** — un cliente nos retiene al pagarnos y nos entrega su comprobante. Para
  nosotros es un anticipo a favor (crédito contra el IVA / la renta a pagar).
  Asiento: D `4770` ret. IVA sufrida / D `4771` ret. renta sufrida / H cliente.
"""
from __future__ import annotations

import sqlite3
from datetime import date

from . import config
from .asientos import Linea, registrar as _asiento
from .db import auditar

CTA_RET_IVA_PAGAR = "4752"
CTA_RET_RENTA_PAGAR = "4753"
CTA_RET_IVA_SUFRIDA = "4770"
CTA_RET_RENTA_SUFRIDA = "4771"


class ErrorRetencion(Exception):
    pass


def tasas(con) -> dict:
    return {
        "iva": config.get_float(con, "py_ret_iva_tasa", 0.30),
        "renta": config.get_float(con, "py_ret_renta_tasa", 0.0),
        "es_agente": config.get(con, "es_agente_retencion", "0") == "1",
    }


def calcular(con, *, iva_factura: float = 0.0, base_renta: float = 0.0,
             tasa_iva: float | None = None, tasa_renta: float | None = None) -> dict:
    """Importes de retención a partir del IVA de la factura y/o la base de renta."""
    t = tasas(con)
    ti = t["iva"] if tasa_iva is None else tasa_iva
    tr = t["renta"] if tasa_renta is None else tasa_renta
    ret_iva = round((iva_factura or 0.0) * ti, config.decimales(con))
    ret_renta = round((base_renta or 0.0) * tr, config.decimales(con))
    return {"iva": ret_iva, "renta": ret_renta, "total": round(ret_iva + ret_renta, config.decimales(con)),
            "tasa_iva": ti, "tasa_renta": tr}


def _tercero(con, tercero_id):
    fila = con.execute("SELECT * FROM tercero WHERE id = ?", (tercero_id,)).fetchone()
    if fila is None:
        raise ErrorRetencion(f"El tercero {tercero_id} no existe")
    return fila


def registrar(con, sentido: str, tercero_id: int, fecha: str, *,
              ret_iva: float = 0.0, ret_renta: float = 0.0, base: float = 0.0,
              tasa_iva: float | None = None, tasa_renta: float | None = None,
              numero: str | None = None, timbrado: str | None = None,
              factura_id: int | None = None, documento_id: int | None = None,
              aplicacion_id: int | None = None, asiento_id: int | None = None,
              generar_asiento: bool = True, usuario: str = "sistema",
              commit: bool = True) -> list[int]:
    """Registra la(s) retención(es). Si no se pasa `asiento_id`, genera uno propio.

    Devuelve los ids de las filas `retencion` creadas (una por tipo con importe > 0).
    """
    sentido = sentido.upper()
    if sentido not in ("PRACTICADA", "SUFRIDA"):
        raise ErrorRetencion("sentido debe ser PRACTICADA o SUFRIDA")
    t = _tercero(con, tercero_id)
    ret_iva = round(ret_iva or 0.0, config.decimales(con))
    ret_renta = round(ret_renta or 0.0, config.decimales(con))
    if ret_iva <= 0 and ret_renta <= 0:
        raise ErrorRetencion("La retención no tiene importe")

    # el asiento (si se genera) y las filas `retencion` entran juntos en UNA
    # transacción: antes, con el commit=True default, `_asiento(...,
    # commit=commit)` comiteaba el asiento YA, y si el INSERT INTO retencion
    # de abajo fallaba después, quedaba un asiento comiteado y huérfano —
    # ninguna fila `retencion` lo referencia.
    try:
        asiento_auto = 0
        if asiento_id is None and generar_asiento:
            asiento_auto = 1
            cta_tercero = t["cuenta"] or ("4300" if t["tipo"] == "CLIENTE" else "4000")
            total = round(ret_iva + ret_renta, config.decimales(con))
            if sentido == "PRACTICADA":
                lineas = [Linea(cta_tercero, debe=total)]
                if ret_iva > 0:
                    lineas.append(Linea(CTA_RET_IVA_PAGAR, haber=ret_iva))
                if ret_renta > 0:
                    lineas.append(Linea(CTA_RET_RENTA_PAGAR, haber=ret_renta))
                concepto = f"Retención practicada a {t['nombre']}"
            else:
                lineas = []
                if ret_iva > 0:
                    lineas.append(Linea(CTA_RET_IVA_SUFRIDA, debe=ret_iva))
                if ret_renta > 0:
                    lineas.append(Linea(CTA_RET_RENTA_SUFRIDA, debe=ret_renta))
                lineas.append(Linea(cta_tercero, haber=total))
                concepto = f"Retención sufrida de {t['nombre']}"
            asiento_id = _asiento(con, fecha, concepto, lineas,
                                  referencia=numero or "RET", usuario=usuario, commit=False)

        _tc = tasas(con)
        tv = _tc["iva"] if tasa_iva is None else tasa_iva
        tr = _tc["renta"] if tasa_renta is None else tasa_renta
        ids = []
        for tipo, importe, tasa in (("IVA", ret_iva, tv), ("RENTA", ret_renta, tr)):
            if importe <= 0:
                continue
            base_tipo = round(importe / tasa, config.decimales(con)) if tasa else (base or importe)
            cur = con.execute(
                "INSERT INTO retencion (sentido, tipo, tercero_id, factura_id, documento_id, "
                "aplicacion_id, fecha, numero, timbrado, base, tasa, importe, asiento_id, asiento_auto) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sentido, tipo, tercero_id, factura_id, documento_id, aplicacion_id, fecha,
                 numero, timbrado, base_tipo, tasa, importe, asiento_id, asiento_auto),
            )
            ids.append(cur.lastrowid)
            auditar(con, "registrar", "retencion", cur.lastrowid,
                    f"{sentido} {tipo} {importe} tercero={tercero_id}", usuario)
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    return ids


def listar(con, *, sentido: str | None = None, desde: str | None = None,
           hasta: str | None = None, orden: str = "asc") -> list[dict]:
    sql = ("SELECT r.*, t.nombre AS tercero, t.nif "
           "FROM retencion r JOIN tercero t ON t.id = r.tercero_id WHERE 1=1")
    params: list = []
    if sentido:
        sql += " AND r.sentido = ?"; params.append(sentido.upper())
    if desde:
        sql += " AND r.fecha >= ?"; params.append(desde)
    if hasta:
        sql += " AND r.fecha <= ?"; params.append(hasta)
    d = "DESC" if orden == "desc" else "ASC"
    sql += f" ORDER BY r.fecha {d}, r.id {d}"
    return [dict(x) for x in con.execute(sql, params).fetchall()]


def anular(con, retencion_id: int, fecha: str | None = None, usuario: str = "sistema",
           *, commit: bool = True) -> None:
    from . import asientos
    r = con.execute("SELECT * FROM retencion WHERE id = ?", (retencion_id,)).fetchone()
    if r is None:
        raise ErrorRetencion(f"La retención {retencion_id} no existe")
    if r["estado"] == "ANULADA":
        raise ErrorRetencion("La retención ya está anulada")
    if not r["asiento_auto"] and r["aplicacion_id"]:
        raise ErrorRetencion(
            "Esta retención forma parte de un cobro/pago; anulá ese cobro/pago para revertirla")
    # solo se revierte el asiento si la retención lo generó ella misma (no si comparte
    # el asiento de un cobro/pago) y ninguna otra retención viva lo usa
    otras = con.execute(
        "SELECT COUNT(*) FROM retencion WHERE asiento_id = ? AND id != ? AND estado = 'REGISTRADA'",
        (r["asiento_id"], retencion_id)).fetchone()[0]
    # revertir el asiento y marcar la retención ANULADA entran juntos en UNA
    # transacción: antes, con el commit=True default, asientos.anular(...,
    # commit=commit) comiteaba la reversión ACÁ MISMO — si algo fallaba
    # después (p. ej. auditar()), la retención quedaba REGISTRADA con su
    # asiento ya revertido, y un segundo intento de anularla chocaba con
    # "el asiento ya está anulado" sin ninguna forma de destrabarla
    try:
        if r["asiento_auto"] and r["asiento_id"] and not otras:
            asientos.anular(con, r["asiento_id"], fecha or date.today().isoformat(),
                            usuario=usuario, commit=False)
        con.execute("UPDATE retencion SET estado = 'ANULADA' WHERE id = ?", (retencion_id,))
        auditar(con, "anular", "retencion", retencion_id, r["numero"] or "", usuario)
        if commit:
            con.commit()
    except asientos.ErrorAsiento as e:
        if commit:
            con.rollback()
        raise ErrorRetencion(f"No se pudo anular el asiento: {e}") from e
    except Exception:
        if commit:
            con.rollback()
        raise


def libro(con, periodo: str, sentido: str) -> dict:
    """Libro de retenciones del período (AAAA-MM) por sentido."""
    ini, fin = periodo + "-01", periodo + "-31"
    filas = listar(con, sentido=sentido, desde=ini, hasta=fin)
    vivas = [f for f in filas if f["estado"] == "REGISTRADA"]
    tot = {
        "iva": round(sum(f["importe"] for f in vivas if f["tipo"] == "IVA"), config.decimales(con)),
        "renta": round(sum(f["importe"] for f in vivas if f["tipo"] == "RENTA"), config.decimales(con)),
    }
    tot["total"] = round(tot["iva"] + tot["renta"], config.decimales(con))
    return {"periodo": periodo, "sentido": sentido.upper(), "filas": filas, "totales": tot}


# --------------------------------------------------------------- comprobante de retención
def _next_numero_ret(con, est: str, punto: str) -> str:
    # el último tramo de 7 dígitos se saca en Python, no en SQL: SUBSTR(x, -7)
    # significa "los últimos 7 caracteres" en SQLite pero "desde la posición -7"
    # (o sea: la cadena entera) en PostgreSQL — con datos reales el CAST a
    # entero fallaba ahí en producción a partir del segundo comprobante.
    filas = con.execute(
        "SELECT numero FROM retencion WHERE sentido='PRACTICADA' AND numero LIKE ?",
        (f"{est}-{punto}-%",)).fetchall()
    ultimo = max((int(f["numero"][-7:]) for f in filas if f["numero"]), default=0)
    return f"{est}-{punto}-{ultimo + 1:07d}"


def numerar(con, retencion_ids: list[int], usuario: str = "sistema") -> str:
    """Asigna número + timbrado de comprobante de retención a un grupo de filas."""
    est = config.get(con, "ret_establecimiento", "001")
    punto = config.get(con, "ret_punto", "001")
    timb = config.get(con, "ret_timbrado", "") or config.get(con, "fe_timbrado", "")
    q = ",".join("?" for _ in retencion_ids)
    # bajo concurrencia (dos usuarios/pestañas numerando casi al mismo tiempo)
    # dos transacciones pueden calcular el mismo "próximo número" antes de
    # que cualquiera confirme — el índice único de `retencion.numero`
    # (esquema.sql) hace que la que pierde la carrera falle en vez de emitir
    # un comprobante legal duplicado; acá se reintenta con el siguiente
    # número en vez de propagarle a quien llama una excepción cruda de la base
    for intento in range(5):
        numero = _next_numero_ret(con, est, punto)
        try:
            con.execute(f"UPDATE retencion SET numero=?, timbrado=? WHERE id IN ({q})",
                        [numero, timb, *retencion_ids])
            break
        except sqlite3.IntegrityError:
            con.rollback()
            if intento == 4:
                raise ErrorRetencion(
                    "No se pudo asignar un número de comprobante único tras varios "
                    "intentos (numeración simultánea) — reintentá de nuevo")
    auditar(con, "numerar", "retencion", numero, str(retencion_ids), usuario)
    con.commit()
    return numero


def comprobante(con, ref) -> dict:
    """Datos del comprobante de retención. `ref` = id de una fila o el `numero`."""
    if isinstance(ref, int) or str(ref).isdigit():
        r0 = con.execute("SELECT * FROM retencion WHERE id=?", (int(ref),)).fetchone()
        if r0 is None:
            raise ErrorRetencion("La retención no existe")
        clave, valor = ("numero", r0["numero"]) if r0["numero"] else ("asiento_id", r0["asiento_id"])
    else:
        clave, valor = "numero", ref
    filas = con.execute(
        f"SELECT r.*, t.nombre AS tercero, t.nif AS tercero_ruc "
        f"FROM retencion r JOIN tercero t ON t.id = r.tercero_id "
        f"WHERE r.{clave} = ? AND r.estado='REGISTRADA' ORDER BY r.tipo", (valor,)).fetchall()
    if not filas:
        raise ErrorRetencion("Sin retenciones para ese comprobante")
    f = filas[0]
    por_tipo = {x["tipo"]: dict(x) for x in filas}
    origen = None
    fid = f["factura_id"]
    if not fid and f["documento_id"]:
        fr = con.execute("SELECT id FROM factura WHERE documento_id=?", (f["documento_id"],)).fetchone()
        fid = fr["id"] if fr else None
    if fid:
        fx = con.execute("SELECT numero, fecha, total FROM factura WHERE id=?", (fid,)).fetchone()
        if fx:
            origen = {"tipo": "Factura", "numero": fx["numero"], "fecha": fx["fecha"], "total": fx["total"]}
    elif f["documento_id"]:
        dx = con.execute("SELECT numero, fecha, importe FROM documento WHERE id=?",
                         (f["documento_id"],)).fetchone()
        if dx:
            origen = {"tipo": "Documento", "numero": dx["numero"], "fecha": dx["fecha"],
                      "total": dx["importe"]}
    return {
        "sentido": f["sentido"], "numero": f["numero"], "timbrado": f["timbrado"],
        "fecha": f["fecha"],
        "agente": {"ruc": f"{config.get(con,'fe_ruc','')}-{config.get(con,'fe_dv','')}",
                   "nombre": config.get(con, "fe_razon_social", "")},
        "retenido": {"ruc": f["tercero_ruc"], "nombre": f["tercero"]},
        "origen": origen,
        "iva": ({"base": por_tipo["IVA"]["base"], "tasa": por_tipo["IVA"]["tasa"],
                 "importe": por_tipo["IVA"]["importe"]} if "IVA" in por_tipo else None),
        "renta": ({"base": por_tipo["RENTA"]["base"], "tasa": por_tipo["RENTA"]["tasa"],
                   "importe": por_tipo["RENTA"]["importe"]} if "RENTA" in por_tipo else None),
        "total_retenido": round(sum(x["importe"] for x in filas), config.decimales(con)),
    }


def comprobante_html(con, ref) -> str:
    import html as _h
    c = comprobante(con, ref)
    g = lambda n: f"{n:,.0f}".replace(",", ".")
    def bloque(nom, d):
        if not d:
            return ""
        return (f"<tr><td>{nom}</td><td class='n'>{g(d['base'])}</td>"
                f"<td class='n'>{d['tasa']*100:.2f}%</td><td class='n'>{g(d['importe'])}</td></tr>")
    org = ""
    if c["origen"]:
        org = (f"<div class='box'>Comprobante que origina la retención: "
               f"{c['origen']['tipo']} {c['origen']['numero']} · {c['origen']['fecha']} · "
               f"{g(c['origen']['total'])} Gs</div>")
    return f"""<!doctype html><html lang="es"><meta charset="utf-8">
<title>Comprobante de retención {c['numero'] or ''}</title>
<style>
 body{{font:13px/1.5 system-ui,sans-serif;color:#111;max-width:640px;margin:20px auto;padding:0 16px}}
 h1{{font-size:16px;margin:0}} .box{{border:1px solid #999;border-radius:6px;padding:10px 12px;margin:8px 0}}
 table{{width:100%;border-collapse:collapse;margin:10px 0}} th,td{{border:1px solid #bbb;padding:6px 8px;text-align:left}}
 td.n,th.n{{text-align:right;font-variant-numeric:tabular-nums}} .muted{{color:#666}}
 @media print{{body{{margin:0}}}}
</style>
<h1>Comprobante de retención {"Nº " + c['numero'] if c['numero'] else "(sin numerar)"}</h1>
<p class="muted">{'Timbrado ' + c['timbrado'] if c['timbrado'] else ''} · Fecha: {c['fecha']}</p>
<div class="box"><b>Agente de retención:</b> {_h.escape(c['agente']['nombre'])} · RUC {c['agente']['ruc']}</div>
<div class="box"><b>Sujeto retenido:</b> {_h.escape(c['retenido']['nombre'] or '')} · RUC {c['retenido']['ruc'] or 's/d'}</div>
{org}
<table><thead><tr><th>Concepto</th><th class="n">Base</th><th class="n">Tasa</th><th class="n">Retenido</th></tr></thead>
<tbody>{bloque('Retención de IVA', c['iva'])}{bloque('Retención de renta', c['renta'])}
<tr><td colspan="3"><b>TOTAL RETENIDO</b></td><td class="n"><b>{g(c['total_retenido'])}</b></td></tr></tbody></table>
<p class="muted" style="font-size:11px">El importe retenido se ingresa a la DNIT por el agente de retención. Este documento respalda el crédito del sujeto retenido.</p>
</html>"""


# Layout del archivo de retenciones para Marangatú (texto delimitado por '|').
# tipo_registro | tipo_id_retenido | id_retenido | nombre_retenido | fecha | nro_comprobante |
# timbrado | tipo_impuesto(1=IVA,2=RENTA) | base | tasa | importe
_CAMPOS_RET = ("tipo_registro", "tipo_id", "id_retenido", "nombre", "fecha", "numero",
               "timbrado", "tipo_impuesto", "base", "tasa", "importe")


def archivo_marangatu(con, periodo: str, sentido: str = "PRACTICADA") -> str:
    from .ruc import digito_verificador
    ini, fin = periodo + "-01", periodo + "-31"
    filas = con.execute(
        "SELECT r.*, t.nombre AS tercero, t.nif AS ruc FROM retencion r "
        "JOIN tercero t ON t.id = r.tercero_id "
        "WHERE r.sentido=? AND r.estado='REGISTRADA' AND r.fecha BETWEEN ? AND ? "
        "ORDER BY r.fecha, r.numero", (sentido.upper(), ini, fin)).fetchall()
    lineas = []
    for r in filas:
        ruc = (r["ruc"] or "").split("-")[0]
        tipo_id = "1" if ruc else "2"
        lineas.append("|".join(str(x) for x in [
            "1", tipo_id, ruc or (r["ruc"] or ""), (r["tercero"] or "")[:60],
            r["fecha"].replace("-", "/") if r["fecha"] else "",
            r["numero"] or "", r["timbrado"] or "",
            "1" if r["tipo"] == "IVA" else "2",
            int(round(r["base"])), f"{r['tasa']*100:.2f}", int(round(r["importe"])),
        ]))
    return "\n".join(lineas) + ("\n" if lineas else "")
