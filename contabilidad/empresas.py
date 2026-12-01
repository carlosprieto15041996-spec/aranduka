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
         "mes_cierre, actividad, email, telefono, notas, "
         "es_agente_retencion, es_agente_percepcion, es_agente_informacion, "
         "tiene_empleados, exenta_anticipo_ire, ips_planilla, inicio_actividades, obligaciones_ruc, "
         "activa, creado_en")

TIPOS_PERSONA = ("fisica", "juridica")
REGIMENES_IVA = ("general", "simplificado", "ninguno")
REGIMENES_RENTA = ("ire_general", "ire_simple", "resimple", "irp", "ninguno")
# zona / código de planilla del IPS (ver vencimientos.IPS_DIA_POR_PLANILLA)
PLANILLAS_IPS = ("domestico", "zona_0001_0002", "zona_0051_9999", "agro",
                 "zona_0006_0008", "zona_0003_0005")
# campos booleanos de la ficha fiscal (0/1); se preservan aunque lleguen como False
CAMPOS_FISCAL_BOOL = ("es_agente_retencion", "es_agente_percepcion", "es_agente_informacion",
                      "tiene_empleados", "exenta_anticipo_ire")
CAMPOS_FICHA = ("nombre", "ruc", "tipo_persona", "regimen_iva", "regimen_renta",
                "mes_cierre", "actividad", "email", "telefono", "notas",
                "inicio_actividades", "obligaciones_ruc", "ips_planilla", *CAMPOS_FISCAL_BOOL)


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
    for campo in ("actividad", "email", "telefono", "notas", "obligaciones_ruc"):
        if campo in datos:
            out[campo] = (datos[campo] or "").strip() or None
    if "inicio_actividades" in datos:
        v = (datos["inicio_actividades"] or "").strip()
        if v:
            try:
                date.fromisoformat(v)
            except ValueError:
                raise ErrorEmpresa("inicio_actividades debe ser una fecha AAAA-MM-DD")
        out["inicio_actividades"] = v or None
    if "ips_planilla" in datos:
        v = (datos["ips_planilla"] or "").strip().lower() or None
        if v is not None and v not in PLANILLAS_IPS:
            raise ErrorEmpresa(f"ips_planilla: valor no válido ({v})")
        out["ips_planilla"] = v
    for campo in CAMPOS_FISCAL_BOOL:
        if campo in datos:              # 'in', no .get(): no perder un False explícito
            out[campo] = 1 if datos[campo] else 0
    return out


def _equipos(con_control) -> dict[str, list[dict]]:
    """{slug: [{usuario, nombre, encargado}]} para todas las empresas, en 1 consulta."""
    out: dict[str, list[dict]] = {}
    for r in con_control.execute(
            "SELECT eu.empresa_slug, eu.usuario, eu.encargado, u.nombre "
            "FROM empresa_usuario eu LEFT JOIN usuario u ON u.usuario = eu.usuario "
            "ORDER BY eu.encargado DESC, eu.usuario"):
        out.setdefault(r["empresa_slug"], []).append(
            {"usuario": r["usuario"], "nombre": r["nombre"] or r["usuario"],
             "encargado": bool(r["encargado"])})
    return out


def listar(con_control, *, usuario: str | None = None, solo_asignadas: bool = False) -> list[dict]:
    sql = f"SELECT {_COLS} FROM empresa"
    params: list = []
    if solo_asignadas:
        sql += (" WHERE slug IN (SELECT empresa_slug FROM empresa_usuario WHERE usuario = ?)")
        params.append(usuario or "")
    sql += " ORDER BY activa DESC, nombre"
    filas = [dict(r) for r in con_control.execute(sql, params)]
    equipos = _equipos(con_control)
    for e in filas:
        eq = equipos.get(e["slug"], [])
        e["equipo"] = eq
        enc = next((m for m in eq if m["encargado"]), None)
        e["encargado"] = enc["nombre"] if enc else None
        e["encargado_usuario"] = enc["usuario"] if enc else None
    return filas


def equipo(con_control, slug: str) -> list[dict]:
    return _equipos(con_control).get(slug, [])


def disponibles(con_control) -> list[dict]:
    """Clientes activos que todavía no tomó ningún operador (pool libre)."""
    filas = [dict(r) for r in con_control.execute(
        f"SELECT {_COLS} FROM empresa WHERE activa = 1 AND slug NOT IN "
        "(SELECT empresa_slug FROM empresa_usuario) ORDER BY nombre")]
    for e in filas:
        e["equipo"] = []
        e["encargado"] = e["encargado_usuario"] = None
    return filas


def reclamar(con_control, slug: str, usuario: str, actor: str = "sistema") -> dict:
    """Un operador se asigna a sí mismo un cliente libre. Falla si ya lo tomó otro."""
    if not existe(con_control, slug):
        raise ErrorEmpresa("La empresa no existe")
    eq = con_control.execute(
        "SELECT usuario FROM empresa_usuario WHERE empresa_slug = ?", (slug,)).fetchall()
    if eq:
        if any(r["usuario"] == usuario for r in eq):
            return dict(obtener(con_control, slug))
        nombres = ", ".join(r["usuario"] for r in eq)
        raise ErrorEmpresa(f"Ese cliente ya lo tomó otro operador ({nombres}). Pedile al administrador si necesitás acceso.")
    asignar(con_control, slug, usuario, encargado=True, actor=actor)
    return dict(obtener(con_control, slug))


def puede_ver(con_control, slug: str, usuario: str | None, rol: str | None) -> bool:
    if (rol or "").upper() == "ADMIN":
        return True
    if not usuario:
        return True   # seguridad desactivada
    return con_control.execute(
        "SELECT 1 FROM empresa_usuario WHERE empresa_slug = ? AND usuario = ?",
        (slug, usuario)).fetchone() is not None


def asignar(con_control, slug: str, usuario: str, *, encargado: bool = False,
            actor: str = "sistema") -> None:
    if not existe(con_control, slug):
        raise ErrorEmpresa("La empresa no existe")
    if con_control.execute("SELECT 1 FROM usuario WHERE usuario = ?", (usuario,)).fetchone() is None:
        raise ErrorEmpresa(f"El usuario '{usuario}' no existe")
    ya = con_control.execute(
        "SELECT 1 FROM empresa_usuario WHERE empresa_slug = ? AND usuario = ?", (slug, usuario)).fetchone()
    if ya:
        con_control.execute("UPDATE empresa_usuario SET encargado = ? WHERE empresa_slug = ? AND usuario = ?",
                            (int(encargado), slug, usuario))
    else:
        con_control.execute("INSERT INTO empresa_usuario (empresa_slug, usuario, encargado) VALUES (?, ?, ?)",
                            (slug, usuario, int(encargado)))
    if encargado:   # un solo encargado principal por cliente
        con_control.execute("UPDATE empresa_usuario SET encargado = 0 "
                            "WHERE empresa_slug = ? AND usuario <> ?", (slug, usuario))
    auditar(con_control, "asignar", "empresa", slug,
            f"{usuario}{' (encargado)' if encargado else ''}", actor)
    con_control.commit()


def desasignar(con_control, slug: str, usuario: str, actor: str = "sistema") -> None:
    con_control.execute("DELETE FROM empresa_usuario WHERE empresa_slug = ? AND usuario = ?",
                        (slug, usuario))
    auditar(con_control, "desasignar", "empresa", slug, usuario, actor)
    con_control.commit()


def obtener(con_control, slug: str):
    return con_control.execute("SELECT * FROM empresa WHERE slug = ?", (slug,)).fetchone()


def existe(con_control, slug: str) -> bool:
    return obtener(con_control, slug) is not None


def _sembrar_base(slug: str, ficha: dict, plan_base: bool) -> None:
    crear_base_empresa(slug)
    c = conectar_empresa(slug)
    try:
        inicializar(c, forzar=True)   # base recién creada: siempre correr el DDL + plan
        from .asientos import asegurar_ejercicio
        asegurar_ejercicio(c, date.today().year)
        config.set(c, "fe_razon_social", ficha["nombre"])
        if ficha.get("ruc"):
            config.set(c, "fe_ruc", ficha["ruc"])
            if ficha.get("dv") is not None:
                config.set(c, "fe_dv", str(ficha["dv"]))
        if ficha.get("es_agente_retencion"):
            config.set(c, "es_agente_retencion", "1")
        elif ficha.get("regimen_renta") == "resimple" or ficha.get("regimen_iva") == "ninguno":
            config.set(c, "es_agente_retencion", "0")
        if plan_base:
            from . import cuentas
            from .plan_base import PLAN_BASE
            cuentas.cargar_plan(c, PLAN_BASE)
        c.commit()
    finally:
        c.close()


def crear(con_control, nombre: str, ruc: str | None = None, *,
          ficha: dict | None = None, plan_base: bool = True, encargado: str | None = None,
          usuario: str = "sistema") -> dict:
    datos = dict(ficha or {})
    datos.setdefault("nombre", nombre)
    if ruc is not None and "ruc" not in datos:
        datos["ruc"] = ruc
    f = _normalizar_ficha(datos)
    f.setdefault("nombre", (nombre or "").strip())
    if not f.get("nombre"):
        raise ErrorEmpresa("El nombre de la empresa es obligatorio")

    # evitar clientes duplicados: mismo RUC, o mismo nombre sin RUC
    if f.get("ruc"):
        dup = con_control.execute("SELECT nombre FROM empresa WHERE ruc = ?", (f["ruc"],)).fetchone()
        if dup:
            raise ErrorEmpresa(
                f"Ya existe un cliente con el RUC {f['ruc']}: «{dup['nombre']}». "
                "Buscalo en la lista de clientes o pedile al administrador que te lo asigne.")
    else:
        dup = con_control.execute("SELECT 1 FROM empresa WHERE lower(nombre) = lower(?)",
                                  (f["nombre"],)).fetchone()
        if dup:
            raise ErrorEmpresa(f"Ya existe un cliente llamado «{f['nombre']}». "
                               "Buscalo en la lista o cargale el RUC para diferenciarlo.")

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
    try:
        # sembrar ANTES de comitear el alta en el directorio: si falla, se
        # descarta el INSERT de arriba (rollback) en vez de dejar una empresa
        # registrada en el directorio sin una base de datos funcional detrás.
        _sembrar_base(slug, f, plan_base)
    except Exception:
        con_control.rollback()
        raise
    auditar(con_control, "crear", "empresa", cur.lastrowid, f"{f['nombre']} ({slug})", usuario)
    con_control.commit()
    if encargado:
        try:
            asignar(con_control, slug, encargado, encargado=True, actor=usuario)
        except ErrorEmpresa:
            pass
    return dict(obtener(con_control, slug))


def actualizar(con_control, slug: str, cambios: dict, usuario: str = "sistema") -> dict:
    if not existe(con_control, slug):
        raise ErrorEmpresa("La empresa no existe")
    f = _normalizar_ficha({k: v for k, v in cambios.items() if k in CAMPOS_FICHA})
    if not f:
        return dict(obtener(con_control, slug))
    sets = ", ".join(f"{k} = ?" for k in f)
    con_control.execute(f"UPDATE empresa SET {sets} WHERE slug = ?", [*f.values(), slug])
    # reflejar razón social / RUC en la base de la propia empresa. Es un
    # "mejor esfuerzo": si la base del cliente está momentáneamente
    # inalcanzable no hace falta abortar la edición del directorio (la fuente
    # de verdad es la base de control), pero el fallo NO puede quedar
    # silencioso -- si no, control y cliente divergen sin que nadie se entere.
    sync_error = None
    try:
        c = conectar_empresa(slug)
        try:
            if "nombre" in f:
                config.set(c, "fe_razon_social", f["nombre"])
            if "ruc" in f and f["ruc"]:
                config.set(c, "fe_ruc", f["ruc"])
                if f.get("dv") is not None:
                    config.set(c, "fe_dv", str(f["dv"]))
            if "es_agente_retencion" in f:   # el cálculo contable del cliente lo lee de su propia base
                config.set(c, "es_agente_retencion", str(f["es_agente_retencion"]))
            c.commit()
        finally:
            c.close()
    except Exception as e:  # noqa: BLE001
        sync_error = str(e)
    detalle = ", ".join(f.keys())
    if sync_error:
        detalle += f" (no se pudo reflejar en la base del cliente: {sync_error})"
    auditar(con_control, "editar", "empresa", slug, detalle, usuario)
    con_control.commit()
    r = dict(obtener(con_control, slug))
    if sync_error:
        r["sync_error"] = sync_error
    return r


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
    # se marca inactiva y se comitea ANTES del paso irreversible: si el borrado
    # de la base física falla, o si falla el borrado posterior de las filas de
    # la base de control, el directorio no queda mostrando una empresa
    # "activa" cuya base de datos ya no existe -- en el peor caso queda
    # inactiva y a medio borrar, visiblemente rota, en vez de silenciosamente
    # inconsistente.
    con_control.execute("UPDATE empresa SET activa = 0 WHERE slug = ?", (slug,))
    con_control.commit()
    try:
        eliminar_base_empresa(slug)
    except Exception as e:  # noqa: BLE001
        raise ErrorEmpresa(f"No se pudo eliminar la base de datos del cliente: {e}") from e
    con_control.execute("DELETE FROM empresa_usuario WHERE empresa_slug = ?", (slug,))
    con_control.execute("DELETE FROM presentacion WHERE empresa_slug = ?", (slug,))
    con_control.execute("DELETE FROM empresa WHERE slug = ?", (slug,))
    auditar(con_control, "eliminar", "empresa", slug, None, usuario)
    con_control.commit()
