"""Tablero del estudio contable: estado de todos los clientes en una pantalla.

Recorre el directorio de empresas (base de control) y, para cada una, abre su
base y calcula unos pocos indicadores del período: movimientos, posición de IVA,
cartera vencida y la fecha de vencimiento en la SET.
"""
from __future__ import annotations

import calendar
from datetime import date

from . import config
from .db import conectar_empresa, inicializar

# Calendario perpetuo de vencimientos de la SET (RG 38/2020): el día de
# presentación del mes siguiente según la última cifra del RUC.
VENCIMIENTO_SET = {0: 7, 1: 9, 2: 11, 3: 13, 4: 15, 5: 17, 6: 19, 7: 21, 8: 23, 9: 25}


def _rango_periodo(periodo: str) -> tuple[str, str]:
    anio, mes = int(periodo[:4]), int(periodo[5:7])
    ult = calendar.monthrange(anio, mes)[1]
    return f"{periodo}-01", f"{periodo}-{ult:02d}"


def vencimiento_set(ruc: str | None, periodo: str) -> str | None:
    """Fecha (ISO) en que vence la declaración de IVA de `periodo` en la SET."""
    if not ruc:
        return None
    digs = [c for c in str(ruc) if c.isdigit()]
    if not digs:
        return None
    dia = VENCIMIENTO_SET[int(digs[-1])]
    anio, mes = int(periodo[:4]), int(periodo[5:7])
    mes += 1
    if mes > 12:
        mes, anio = 1, anio + 1
    dia = min(dia, calendar.monthrange(anio, mes)[1])
    return date(anio, mes, dia).isoformat()


def _kpis_cliente(con, emp: dict, periodo: str, hoy: str) -> dict:
    d, h = _rango_periodo(periodo)
    out: dict = {"alertas": []}

    fila = con.execute(
        "SELECT MAX(fecha) AS u, "
        "SUM(CASE WHEN fecha BETWEEN ? AND ? THEN 1 ELSE 0 END) AS n "
        "FROM asiento WHERE anulado = 0", (d, h)).fetchone()
    out["ultimo_asiento"] = fila["u"]
    out["asientos_periodo"] = fila["n"] or 0

    if (emp.get("regimen_iva") or "general") != "ninguno":
        try:
            from .libros_fiscales import resumen_iva
            r = resumen_iva(con, d, h)
            out["iva"] = {"debito": r["debito_fiscal"], "credito": r["credito_fiscal"],
                          "saldo": r["saldo"], "resultado": r["resultado"]}
        except Exception:
            out["iva"] = None

    try:
        from . import cartera
        pend = cartera.pendientes(con, "COBRAR", hoy)
        out["cobrar_vencido"] = round(sum(f["pendiente"] for f in pend if f["dias_vencido"] > 0), 2)
    except Exception:
        out["cobrar_vencido"] = 0.0

    out["vence_iva"] = vencimiento_set(emp.get("ruc"), periodo)

    # alertas
    if not out["asientos_periodo"]:
        out["alertas"].append({"tipo": "sin_movimientos", "texto": "Sin movimientos en el periodo"})
    iva = out.get("iva")
    if iva and iva["resultado"] == "A PAGAR" and iva["saldo"] > 0:
        out["alertas"].append({"tipo": "iva_a_pagar",
                               "texto": f"IVA a pagar: {iva['saldo']:,.0f}"})
    if out["vence_iva"]:
        dias = (date.fromisoformat(out["vence_iva"]) - date.fromisoformat(hoy)).days
        if 0 <= dias <= 5:
            out["alertas"].append({"tipo": "vence_pronto",
                                   "texto": f"IVA vence en {dias} dia(s)"})
        elif dias < 0:
            out["alertas"].append({"tipo": "vencido",
                                   "texto": f"IVA de {periodo} vencido"})
    if out["cobrar_vencido"] > 0:
        out["alertas"].append({"tipo": "cartera",
                               "texto": f"Cartera vencida: {out['cobrar_vencido']:,.0f}"})
    return out


def tablero(con_control, periodo: str | None = None, hoy: str | None = None) -> dict:
    hoy = hoy or date.today().isoformat()
    periodo = periodo or hoy[:7]
    from . import empresas as _emp
    clientes = []
    for emp in _emp.listar(con_control):
        if not emp.get("activa"):
            continue
        fila = {k: emp.get(k) for k in ("slug", "nombre", "ruc", "dv", "tipo_persona",
                                        "regimen_iva", "regimen_renta", "mes_cierre")}
        try:
            c = conectar_empresa(emp["slug"])
            try:
                inicializar(c)
                fila.update(_kpis_cliente(c, emp, periodo, hoy))
            finally:
                c.close()
        except Exception as e:  # una base caída no debe tumbar el tablero
            fila["error"] = str(e)
            fila["alertas"] = [{"tipo": "error", "texto": "No se pudo leer la base"}]
        clientes.append(fila)

    resumen = {
        "clientes": len(clientes),
        "con_alertas": sum(1 for c in clientes if c.get("alertas")),
        "iva_a_pagar_total": round(sum(
            (c.get("iva") or {}).get("saldo", 0)
            for c in clientes if (c.get("iva") or {}).get("resultado") == "A PAGAR"), 2),
    }
    return {"periodo": periodo, "hoy": hoy, "resumen": resumen, "clientes": clientes}
