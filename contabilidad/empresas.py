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


def listar(con_control) -> list[dict]:
    return [dict(r) for r in con_control.execute(
        "SELECT id, slug, nombre, ruc, activa, creado_en FROM empresa "
        "ORDER BY activa DESC, nombre")]


def obtener(con_control, slug: str):
    return con_control.execute("SELECT * FROM empresa WHERE slug = ?", (slug,)).fetchone()


def existe(con_control, slug: str) -> bool:
    return obtener(con_control, slug) is not None


def _sembrar_base(slug: str, nombre: str, ruc: str | None, plan_base: bool) -> None:
    crear_base_empresa(slug)
    c = conectar_empresa(slug)
    try:
        inicializar(c)
        from .asientos import asegurar_ejercicio
        asegurar_ejercicio(c, date.today().year)
        config.set(c, "fe_razon_social", nombre)
        if ruc:
            num = ruc.split("-")[0].strip()
            config.set(c, "fe_ruc", num)
            try:
                from . import ruc as _ruc
                config.set(c, "fe_dv", str(_ruc.digito_verificador(num)))
            except Exception:
                pass
        if plan_base:
            from . import cuentas
            from .plan_base import PLAN_BASE
            cuentas.cargar_plan(c, PLAN_BASE)
        c.commit()
    finally:
        c.close()


def crear(con_control, nombre: str, ruc: str | None = None, *,
          plan_base: bool = True, usuario: str = "sistema") -> dict:
    nombre = (nombre or "").strip()
    if not nombre:
        raise ErrorEmpresa("El nombre de la empresa es obligatorio")
    slug = base = slugificar(nombre)
    n = 2
    while existe(con_control, slug):
        slug = f"{base}_{n}"
        n += 1
    cur = con_control.execute(
        "INSERT INTO empresa (slug, nombre, ruc) VALUES (?, ?, ?)", (slug, nombre, ruc or None))
    con_control.commit()
    _sembrar_base(slug, nombre, ruc, plan_base)
    auditar(con_control, "crear", "empresa", cur.lastrowid, f"{nombre} ({slug})", usuario)
    con_control.commit()
    return {"id": cur.lastrowid, "slug": slug, "nombre": nombre, "ruc": ruc}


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
