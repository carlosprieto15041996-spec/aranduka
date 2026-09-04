"""Padrón RUC de la DNIT (ex SET): autocompletar la razón social a partir del RUC.

Tres fuentes, en orden:
  1. **Caché local** (`padron_ruc` en la base de control) — instantáneo, sin límite.
  2. **Consulta online** a un servicio de padrón (configurable) — para RUC que no
     estén en la caché. El resultado se guarda en la caché.
  3. **Importación masiva** del padrón oficial de la DNIT (`ruc0.zip`..`ruc9.zip`,
     texto delimitado por `|`) — deja todo disponible offline.

El padrón oficial se publica en:
  https://www.dnit.gov.py/web/portal-institucional/listado-de-ruc-con-sus-equivalencias
"""
from __future__ import annotations

import io
import json
import re
import urllib.request
import zipfile
from datetime import date

from . import config
from .ruc import digito_verificador

# Servicio online por defecto (compatible con ruc.sun.com.py). Configurable con
# los parámetros ruc_lookup_online / ruc_lookup_url / ruc_lookup_api_key.
_URL_DEFECTO = "https://ruc.sun.com.py/api/ruc/"

_ESTADOS_OK = {"ACTIVO", "ACTIVE"}


def _solo_num(x: str) -> str:
    """Dígitos del RUC SIN el verificador: 'NNNNNNNN-D' o 'NNNNNNNN' -> 'NNNNNNNN'."""
    return re.sub(r"\D", "", str(x or "").split("-")[0])


# ---------------------------------------------------------------- caché local
def buscar_local(con_control, numero: str) -> dict | None:
    num = _solo_num(numero)
    r = con_control.execute(
        "SELECT ruc, dv, nombre, estado, fuente, actualizado FROM padron_ruc WHERE ruc = ?",
        (num,)).fetchone()
    return dict(r) if r else None


def guardar(con_control, numero: str, nombre: str | None, estado: str | None,
            fuente: str = "online") -> None:
    num = _solo_num(numero)
    if not num:
        return
    dv = digito_verificador(num)
    con_control.execute(
        "INSERT INTO padron_ruc (ruc, dv, nombre, estado, fuente, actualizado) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(ruc) DO UPDATE SET nombre = COALESCE(excluded.nombre, padron_ruc.nombre), "
        "estado = COALESCE(excluded.estado, padron_ruc.estado), "
        "fuente = excluded.fuente, actualizado = excluded.actualizado",
        (num, dv, (nombre or "").strip() or None, (estado or "").strip() or None,
         fuente, date.today().isoformat()))
    con_control.commit()


def buscar_por_nombre(con_control, texto: str, limite: int = 15) -> list[dict]:
    t = f"%{(texto or '').strip()}%"
    if len(t) < 4:
        return []
    # UPPER() en los dos lados en vez de LIKE a secas: LIKE es insensible a
    # mayúsculas en SQLite (por defecto, ASCII) pero sensible en PostgreSQL —
    # sin esto, buscar "acme" no encontraba "ACME S.A." en producción.
    return [dict(r) for r in con_control.execute(
        "SELECT ruc, dv, nombre, estado FROM padron_ruc "
        "WHERE UPPER(nombre) LIKE UPPER(?) ORDER BY (estado = 'ACTIVO') DESC, nombre LIMIT ?",
        (t, limite))]


# ---------------------------------------------------------------- consulta online
def _consultar_online(con_control, numero: str) -> dict | None:
    num = _solo_num(numero)
    base = config.get(con_control, "ruc_lookup_url", _URL_DEFECTO) or _URL_DEFECTO
    api_key = config.get(con_control, "ruc_lookup_api_key", "") or ""
    url = base.rstrip("/") + "/" + f"{num}-{digito_verificador(num)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Aranduka/1.0"})
    if api_key:
        req.add_header("X-API-Key", api_key)
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None
    # tolerar varias formas de respuesta
    d = data.get("data") if isinstance(data, dict) and "data" in data else data
    if isinstance(d, list):
        d = d[0] if d else None
    if not isinstance(d, dict):
        return None
    nombre = d.get("name") or d.get("nombre") or d.get("razonSocial") or d.get("razon_social")
    estado = d.get("state") or d.get("estado")
    if not nombre:
        return None
    return {"nombre": nombre.strip(), "estado": (estado or "").strip() or None}


def consultar(con_control, numero: str, online: bool = True) -> dict:
    """Devuelve {ruc, dv, ruc_completo, nombre, estado, fuente, activo}.

    `nombre` es None si no se pudo resolver (igual devuelve el DV calculado).
    """
    num = _solo_num(numero)
    dv = digito_verificador(num) if num else None
    out = {"ruc": num, "dv": dv,
           "ruc_completo": f"{num}-{dv}" if num else None,
           "nombre": None, "estado": None, "fuente": None, "activo": None}
    if not num:
        return out

    loc = buscar_local(con_control, num)
    if loc and loc.get("nombre"):
        out.update(nombre=loc["nombre"], estado=loc.get("estado"),
                   fuente=loc.get("fuente") or "padron")
    elif online and config.get(con_control, "ruc_lookup_online", "1") == "1":
        res = _consultar_online(con_control, num)
        if res:
            guardar(con_control, num, res["nombre"], res.get("estado"), "online")
            out.update(nombre=res["nombre"], estado=res.get("estado"), fuente="online")

    if out["estado"]:
        out["activo"] = out["estado"].upper() in _ESTADOS_OK
    return out


# ---------------------------------------------------------------- importación masiva
# Layout del padrón "listado de RUC con sus equivalencias" (texto, delimitador '|'):
#   RUC | RAZON SOCIAL | DV | RUC_ANTERIOR | ESTADO
_CAMPOS_PADRON = ("ruc", "nombre", "dv", "ruc_anterior", "estado")


def _lineas_de_zip(datos: bytes):
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        for nombre in z.namelist():
            if not nombre.lower().endswith((".txt", ".csv")):
                continue
            with z.open(nombre) as fh:
                for raw in fh:
                    yield raw.decode("latin-1", "replace").rstrip("\r\n")


def importar_padron(con_control, archivos: list[bytes]) -> dict:
    """Carga uno o más `rucN.zip` (bytes) en la caché local. Devuelve el conteo."""
    total = 0
    for datos in archivos:
        filas = []
        for linea in _lineas_de_zip(datos):
            if not linea or "|" not in linea:
                continue
            partes = linea.split("|")
            if len(partes) < 3:
                continue
            reg = dict(zip(_CAMPOS_PADRON, partes))
            num = _solo_num(reg.get("ruc"))
            if not num:
                continue
            try:
                dv = int(_solo_num(reg.get("dv")) or digito_verificador(num))
            except Exception:
                dv = digito_verificador(num)
            filas.append((num, dv, (reg.get("nombre") or "").strip() or None,
                          (reg.get("estado") or "").strip() or None, "padron",
                          date.today().isoformat()))
        if not filas:
            continue
        con_control.executemany(
            "INSERT INTO padron_ruc (ruc, dv, nombre, estado, fuente, actualizado) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(ruc) DO UPDATE SET nombre = excluded.nombre, "
            "estado = excluded.estado, fuente = 'padron', actualizado = excluded.actualizado",
            filas)
        con_control.commit()
        total += len(filas)
    return {"importados": total,
            "total_padron": con_control.execute("SELECT COUNT(*) FROM padron_ruc").fetchone()[0]}


# URLs del padrón oficial (por si se quiere descargar automáticamente).
DNIT_BASE = "https://www.dnit.gov.py/documents/20123/3434104/"
DNIT_ZIPS = {
    0: "ruc0.zip/c1bd6e75-f666-b92c-456b-80dbd5a1b481",
    1: "ruc1.zip/6df36111-515c-15cd-1f32-d0b8b5af76e5",
    2: "ruc2.zip/1f2cc067-2532-d1e2-0675-cd8e34ff44d4",
    3: "ruc3.zip/1fef0683-0acf-295e-869e-eb88ee3aa92a",
    4: "ruc4.zip/0d9f302e-325d-fd78-cf68-59944165b0e2",
    5: "ruc5.zip/da731a21-b3dd-1418-eed3-5fdc9ecf3459",
    6: "ruc6.zip/18918fba-f542-7d51-df37-c0c4bb74545e",
    7: "ruc7.zip/9cb0425f-b19b-67b4-205d-1380aea6e7a6",
    8: "ruc8.zip/3a2cf8cc-bb65-982a-c768-c2bf44b70bce",
    9: "ruc9.zip/0716f541-c39d-7287-ee11-e3e1623afd06",
}


def descargar_zip_dnit(digito: int) -> bytes:
    url = DNIT_BASE + DNIT_ZIPS[int(digito)]
    req = urllib.request.Request(url, headers={"User-Agent": "Aranduka/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()
