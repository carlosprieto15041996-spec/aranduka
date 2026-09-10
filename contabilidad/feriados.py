"""Calendario de feriados nacionales de Paraguay y traslado al día hábil.

Se usa para calcular los vencimientos de la SET/DNIT: la RG 38/2020 traslada la
fecha de presentación al **primer día hábil siguiente** cuando cae sábado,
domingo o feriado nacional (sin diferir las demás obligaciones del mes).

Fuentes de los feriados
-----------------------
* **Fijos** (religiosos y patrios inamovibles) y **Semana Santa** (Jueves y
  Viernes Santo) se calculan en código — la Pascua por el algoritmo de Computus.
* **Móviles y extraordinarios**: la Ley 7544/2025 deja que el Poder Ejecutivo
  traslade los feriados cívicos al lunes más cercano y decrete hasta 3 feriados
  excepcionales por año. Eso no es predecible, así que los años ya publicados
  viven en `FERIADOS_POR_ANIO` (lista curada de decretos). Para un año sin
  curar, `feriados()` devuelve `estimado=True` y usa la fecha nominal del móvil.
* **Excepciones puntuales**: la tabla `feriado` de la base de control (un asueto
  decretado, o marcar `laborable=1` un feriado que se corrió de fecha).

Todo el módulo trabaja con `datetime.date` y fechas ISO `'AAAA-MM-DD'`.
"""
from __future__ import annotations

import datetime as _dt

# Feriados fijos (mes, día) — religiosos y patrios que nunca se trasladan.
_INAMOVIBLES: dict[tuple[int, int], str] = {
    (1, 1): "Año Nuevo",
    (5, 1): "Día del Trabajador",
    (5, 14): "Día de la Independencia Nacional",
    (5, 15): "Día de la Independencia Nacional",
    (8, 15): "Fundación de Asunción",
    (12, 8): "Día de la Virgen de Caacupé",
    (12, 25): "Navidad",
}

# Feriados cívicos móviles (Ley 7544/2025): fecha nominal. El PE los traslada
# al lunes más cercano por decreto — cuando el año está en FERIADOS_POR_ANIO se
# usa esa lista; si no, se toma la fecha nominal y el resultado es "estimado".
# La Jura de la Constitución (20-jun) recién es feriado desde 2026.
_MOVILES_NOMINAL: dict[tuple[int, int], str] = {
    (3, 1): "Día de los Héroes",
    (6, 12): "Día de la Paz del Chaco",
    (6, 20): "Jura de la Constitución Nacional",   # desde 2026
    (9, 29): "Día de la Batalla de Boquerón",
}
_JURA_DESDE = 2026

# Listas OFICIALES por año: móviles ya trasladados + feriados extraordinarios
# decretados. Fuera de este rango, feriados() marca el resultado como estimado.
# (Confirmado con ABC Color: feriados 2025 y 2026 de Paraguay.)
FERIADOS_POR_ANIO: dict[int, dict[str, str]] = {
    2025: {
        "2025-01-01": "Año Nuevo",
        "2025-03-03": "Día de los Héroes (trasladado del 1-mar)",
        "2025-04-17": "Jueves Santo",
        "2025-04-18": "Viernes Santo",
        "2025-05-01": "Día del Trabajador",
        "2025-05-14": "Día de la Independencia Nacional",
        "2025-05-15": "Día de la Independencia Nacional",
        "2025-06-16": "Día de la Paz del Chaco (trasladado del 12-jun)",
        "2025-08-15": "Fundación de Asunción",
        "2025-09-29": "Día de la Batalla de Boquerón",
        "2025-12-08": "Día de la Virgen de Caacupé",
        "2025-12-25": "Navidad",
        "2025-12-26": "Asueto (decreto extraordinario)",
    },
    2026: {
        "2026-01-01": "Año Nuevo",
        "2026-03-02": "Día de los Héroes (trasladado del 1-mar)",
        "2026-04-02": "Jueves Santo",
        "2026-04-03": "Viernes Santo",
        "2026-05-01": "Día del Trabajador",
        "2026-05-14": "Día de la Independencia Nacional",
        "2026-05-15": "Día de la Independencia Nacional",
        "2026-06-12": "Día de la Paz del Chaco",
        "2026-06-22": "Jura de la Constitución Nacional (trasladado del 20-jun)",
        "2026-06-30": "Feriado extraordinario (decreto)",
        "2026-08-15": "Fundación de Asunción",
        "2026-09-28": "Día de la Batalla de Boquerón (adelantado del 29-sep)",
        "2026-12-08": "Día de la Virgen de Caacupé",
        "2026-12-25": "Navidad",
    },
}


def domingo_de_pascua(anio: int) -> _dt.date:
    """Domingo de Pascua (algoritmo de Computus gregoriano; exacto 1583-4099)."""
    a = anio % 19
    b, c = divmod(anio, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ll = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ll) // 451
    mes = (h + ll - 7 * m + 114) // 31
    dia = ((h + ll - 7 * m + 114) % 31) + 1
    return _dt.date(anio, mes, dia)


def _lunes_mas_cercano(d: _dt.date) -> _dt.date:
    """El lunes más próximo (regla habitual del PE para trasladar cívicos)."""
    if d.weekday() == 0:
        return d
    if d.weekday() <= 3:                 # mar/mié/jue -> lunes anterior
        return d - _dt.timedelta(days=d.weekday())
    return d + _dt.timedelta(days=7 - d.weekday())   # vie/sáb/dom -> lunes siguiente


def _base_calculada(anio: int) -> dict[str, str]:
    """Feriados fijos + Semana Santa + móviles (fecha nominal). Sin decretos."""
    out: dict[str, str] = {}
    for (mes, dia), nombre in _INAMOVIBLES.items():
        out[_dt.date(anio, mes, dia).isoformat()] = nombre
    pascua = domingo_de_pascua(anio)
    out[(pascua - _dt.timedelta(days=3)).isoformat()] = "Jueves Santo"
    out[(pascua - _dt.timedelta(days=2)).isoformat()] = "Viernes Santo"
    for (mes, dia), nombre in _MOVILES_NOMINAL.items():
        if (mes, dia) == (6, 20) and anio < _JURA_DESDE:
            continue
        out[_dt.date(anio, mes, dia).isoformat()] = nombre
    return out


# cache de la parte puramente calculada (no depende de la base de control)
_CACHE_BASE: dict[int, dict[str, str]] = {}


def _con_nombres(anio: int, con_control=None, con_fuente: bool = False):
    """({fecha_iso: nombre}, estimado) del año, con las excepciones de la base.
    Si `con_fuente`, los valores son (nombre, fuente) donde fuente es
    'calculado' | 'ley' | 'decreto' | 'manual' — sólo las != 'calculado' se
    pueden quitar desde la pantalla."""
    if anio in FERIADOS_POR_ANIO:
        base = dict(FERIADOS_POR_ANIO[anio])
        estimado = False
    else:
        if anio not in _CACHE_BASE:
            _CACHE_BASE[anio] = _base_calculada(anio)
        base = dict(_CACHE_BASE[anio])
        estimado = True
    fuentes = {f: "calculado" for f in base}

    if con_control is not None:
        try:
            filas = con_control.execute(
                "SELECT fecha, nombre, laborable, fuente FROM feriado WHERE fecha BETWEEN ? AND ?",
                (f"{anio}-01-01", f"{anio}-12-31")).fetchall()
        except Exception:
            filas = []
        for f in filas:
            if f["laborable"]:
                base.pop(f["fecha"], None)
                fuentes.pop(f["fecha"], None)
            else:
                base[f["fecha"]] = f["nombre"]
                fuentes[f["fecha"]] = f["fuente"] or "manual"
    if con_fuente:
        return {k: (base[k], fuentes.get(k, "calculado")) for k in base}, estimado
    return base, estimado


def feriados(anio: int, con_control=None) -> tuple[set[str], bool]:
    """Conjunto de fechas ISO feriadas del año y si la lista es una estimación.

    `estimado=True` cuando el año no está en `FERIADOS_POR_ANIO` (los feriados
    móviles y extraordinarios pueden no coincidir con el decreto real).
    """
    nombres, estimado = _con_nombres(anio, con_control)
    return set(nombres), estimado


def es_feriado(d: _dt.date, con_control=None) -> bool:
    return d.isoformat() in feriados(d.year, con_control)[0]


def es_habil(d: _dt.date, con_control=None) -> bool:
    """No es sábado, ni domingo, ni feriado nacional."""
    return d.weekday() < 5 and not es_feriado(d, con_control)


def dia_habil_siguiente(d: _dt.date, con_control=None) -> _dt.date:
    """`d` si ya es hábil; si no, el primer día hábil posterior (RG 38/2020)."""
    cur = d
    while not es_habil(cur, con_control):
        cur += _dt.timedelta(days=1)
    return cur


def dia_habil_anterior(d: _dt.date, con_control=None) -> _dt.date:
    """`d` si ya es hábil; si no, el primer día hábil anterior."""
    cur = d
    while not es_habil(cur, con_control):
        cur -= _dt.timedelta(days=1)
    return cur


def listar(anio: int | None = None, con_control=None) -> list[dict]:
    """[{fecha, nombre, fuente, editable, estimado}] ordenado, para la pantalla."""
    anio = anio or _dt.date.today().year
    datos, estimado = _con_nombres(anio, con_control, con_fuente=True)
    out = []
    for f in sorted(datos):
        nombre, fuente = datos[f]
        out.append({"fecha": f, "nombre": nombre, "fuente": fuente,
                    "editable": fuente != "calculado", "estimado": estimado})
    return out


def set_excepcion(con_control, fecha: str, nombre: str, laborable: int = 0,
                  fuente: str = "manual", usuario: str = "sistema") -> dict:
    """Agrega/actualiza una excepción: un asueto decretado, o `laborable=1` para
    anular un feriado calculado que este año se trasladó de fecha."""
    from .db import auditar
    _dt.date.fromisoformat(fecha)   # valida el formato
    con_control.execute(
        "INSERT INTO feriado (fecha, nombre, laborable, fuente) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(fecha) DO UPDATE SET nombre=excluded.nombre, "
        "laborable=excluded.laborable, fuente=excluded.fuente",
        (fecha, nombre, int(bool(laborable)), fuente))
    auditar(con_control, "feriado", "feriado", fecha,
            f"{nombre}{' (laborable)' if laborable else ''}", usuario)
    con_control.commit()
    return {"fecha": fecha, "nombre": nombre, "laborable": bool(laborable), "fuente": fuente}


def borrar_excepcion(con_control, fecha: str, usuario: str = "sistema") -> None:
    from .db import auditar
    con_control.execute("DELETE FROM feriado WHERE fecha = ?", (fecha,))
    auditar(con_control, "feriado_borrar", "feriado", fecha, None, usuario)
    con_control.commit()
