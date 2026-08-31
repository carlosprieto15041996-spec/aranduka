"""Directorio de empresas (clientes del estudio contable).

Vive en la base de **control** (la que nombran DATABASE_URL / CONTABILIDAD_DB).
Cada empresa tiene su propia base de datos con todo el esquema contable, aislada
del resto. `conectar_empresa(slug)` da la conexión a esa base.
"""
from __future__ import annotations

from datetime import date

from . import config
from .db import (auditar, conectar_empresa, crear_base_empresa, eliminar_base_empresa,
                 inicializar, slugificar)


class ErrorEmpresa(Exception):
    pass


_COLS = ("id, slug, nombre, ruc, dv, tipo_persona, regimen_iva, regimen_renta, "
         "mes_cierre, actividad, email, telefono, notas, activa, creado_en")

TIPOS_PERSONA = ("fisica", "juridica")
REGIMENES_IVA = ("general", "simplificado", "ninguno")
REGIMENES_RENTA = ("ire_general", "ire_simple", "resimple", "irp", "ninguno")
CAMPOS_FICHA = ("nombre", "ruc", "tipo_persona", "regimen_iva", "regimen_renta",
                "mes_cierre", "actividad", "email", "telefono", "notas")


def _ruc_y_dv(ruc: str | None):
    """(ruc_sin_dv, dv) validando el dígito verificador. dv=None si no hay RUC.

    Acepta 'NNNNNNNN-D' (valida el DV) o 'NNNNNNNN' (calcula el DV).
    """
    if not ruc or not str(ruc).strip():
        return None, None
    import re as _re
    from . import ruc as _ruc
    txt = str(ruc).strip()
    if "-" in txt:
        num, _, dv = txt.partition("-")
        num = _re.sub(r"\D", "", num)
        dv = _re.sub(r"\D", "", dv)
    else:
        num, dv = _re.sub(r"\D", "", txt), ""
    if not num:
        raise ErrorEmpresa(f"RUC inválido: {ruc}")
    calc = _ruc.digito_verificador(num)
    if dv and int(dv) != calc:
        raise ErrorEmpresa(f"El dígito verificador del RUC no coincide (debería ser {calc}, no {dv})")
    return num, calc


def _normalizar_ficha(datos: dict) -> dict:
    out: dict = {}
    if "nombre" in datos:
        n = (datos["nombre"] or "").strip()
        if not n:
            raise ErrorEmpresa("El nombre de la empresa es obligatorio")
        out["nombre"] = n
    if "ruc" in datos:
        out["ruc"], out["dv"] = _ruc_y_dv(datos.get("ruc"))
    for campo, validos in (("tipo_persona", TIPOS_PERSONA),
                           ("regimen_iva", REGIMENES_IVA),
                           ("regimen_renta", REGIMENES_RENTA)):
        if datos.get(campo):
            v = str(datos[campo]).strip().lower()
            if v not in validos:
                raise ErrorEmpresa(f"{campo}: valor no válido ({v})")
            out[campo] = v
    if datos.get("mes_cierre") is not None:
        try:
            m = int(datos["mes_cierre"])
        except (TypeError, ValueError):
            raise ErrorEmpresa("mes_cierre debe ser un número 1-12")
        if not 1 <= m <= 12:
            raise ErrorEmpresa("mes_cierre debe estar entre 1 y 12")
        out["mes_cierre"] = m
    for campo in ("actividad", "email", "telefono", "notas"):
        if campo in datos:
            out[campo] = (datos[campo] or "").strip() or None
    return out


def listar(con_control) -> list[dict]:
    return [dict(r) for r in con_control.execute(
        f"SELECT {_COLS} FROM empresa ORDER BY activa DESC, nombre")]


def obtener(con_control, slug: str):
    return con_control.execute("SELECT * FROM empresa WHERE slug = ?", (slug,)).fetchone()


def existe(con_control, slug: str) -> bool:
    return obtener(con_control, slug) is not None


def _sembrar_base(slug: str, ficha: dict, plan_base: bool) -> None:
    crear_base_empresa(slug)
    c = conectar_empresa(slug)
    try:
        inicializar(c)
        from .asientos import asegurar_ejercicio
        asegurar_ejercicio(c, date.today().year)
        config.set(c, "fe_razon_social", ficha["nombre"])
        if ficha.get("ruc"):
            config.set(c, "fe_ruc", ficha["ruc"])
            if ficha.get("dv") is not None:
                config.set(c, "fe_dv", str(ficha["dv"]))
        if ficha.get("regimen_renta") == "resimple" or ficha.get("regimen_iva") == "ninguno":
            config.set(c, "es_agente_retencion", "0")
        if plan_base:
            from . import cuentas
            from .plan_base import PLAN_BASE
            cuentas.cargar_plan(c, PLAN_BASE)
        c.commit()
    finally:
        c.close()


def crear(con_control, nombre: str, ruc: str | None = None, *,
          ficha: dict | None = None, plan_base: bool = True, usuario: str = "sistema") -> dict:
    datos = dict(ficha or {})
    datos.setdefault("nombre", nombre)
    if ruc is not None and "ruc" not in datos:
        datos["ruc"] = ruc
    f = _normalizar_ficha(datos)
    f.setdefault("nombre", (nombre or "").strip())
    if not f.get("nombre"):
        raise ErrorEmpresa("El nombre de la empresa es obligatorio")

    slug = base = slugificar(f["nombre"])
    n = 2
    while existe(con_control, slug):
        slug = f"{base}_{n}"
        n += 1

    campos = ["slug"] + [k for k in f]
    vals = [slug] + [f[k] for k in f]
    marc = ", ".join("?" for _ in campos)
    cur = con_control.execute(
        f"INSERT INTO empresa ({', '.join(campos)}) VALUES ({marc})", vals)
    con_control.commit()
    _sembrar_base(slug, f, plan_base)
    auditar(con_control, "crear", "empresa", cur.lastrowid, f"{f['nombre']} ({slug})", usuario)
    con_control.commit()
    return dict(obtener(con_control, slug))


def actualizar(con_control, slug: str, cambios: dict, usuario: str = "sistema") -> dict:
    if not existe(con_control, slug):
        raise ErrorEmpresa("La empresa no existe")
    f = _normalizar_ficha({k: v for k, v in cambios.items() if k in CAMPOS_FICHA})
    if not f:
        return dict(obtener(con_control, slug))
    sets = ", ".join(f"{k} = ?" for k in f)
    con_control.execute(f"UPDATE empresa SET {sets} WHERE slug = ?", [*f.values(), slug])
    # reflejar razón social / RUC en la base de la propia empresa
    try:
        c = conectar_empresa(slug)
        try:
            if "nombre" in f:
                config.set(c, "fe_razon_social", f["nombre"])
            if "ruc" in f and f["ruc"]:
                config.set(c, "fe_ruc", f["ruc"])
                if f.get("dv") is not None:
                    config.set(c, "fe_dv", str(f["dv"]))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass
    auditar(con_control, "editar", "empresa", slug, ", ".join(f.keys()), usuario)
    con_control.commit()
    return dict(obtener(con_control, slug))


def registrar_existente(con_control, slug: str, nombre: str, ruc: str | None = None,
                        usuario: str = "sistema") -> dict:
    """Añade al directorio una base de empresa que YA existe (p. ej. tras una migración)."""
    if existe(con_control, slug):
        raise ErrorEmpresa(f"El slug '{slug}' ya está registrado")
    cur = con_control.execute(
        "INSERT INTO empresa (slug, nombre, ruc) VALUES (?, ?, ?)", (slug, nombre.strip(), ruc or None))
    auditar(con_control, "registrar", "empresa", cur.lastrowid, f"{nombre} ({slug})", usuario)
    con_control.commit()
    return {"id": cur.lastrowid, "slug": slug, "nombre": nombre, "ruc": ruc}


def archivar(con_control, slug: str, activa: bool, usuario: str = "sistema") -> None:
    if not existe(con_control, slug):
        raise ErrorEmpresa("La empresa no existe")
    con_control.execute("UPDATE empresa SET activa = ? WHERE slug = ?", (int(activa), slug))
    auditar(con_control, "activar" if activa else "archivar", "empresa", slug, None, usuario)
    con_control.commit()


def eliminar(con_control, slug: str, usuario: str = "sistema") -> None:
    """Borra la empresa y TODA su base de datos. Irreversible."""
    if not existe(con_control, slug):
        raise ErrorEmpresa("La empresa no existe")
    eliminar_base_empresa(slug)
    con_control.execute("DELETE FROM empresa WHERE slug = ?", (slug,))
    auditar(con_control, "eliminar", "empresa", slug, None, usuario)
    con_control.commit()
