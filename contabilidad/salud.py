"""Salud del sistema: ¿corrieron los trabajos diarios?

El backup y los recordatorios corren en GitHub Actions. Si fallan, GitHub manda
un mail; pero si directamente NO corren (pasó el 29 y 30/09/2026 por un problema
de facturación de GitHub) nadie se entera. Por eso cada trabajo, al terminar
bien, deja un "latido" en la base de control (`POST /cron/latido/<trabajo>`), y
la app avisa cuando un latido es demasiado viejo: un cartel para el ADMIN y un
correo (como mucho uno por día) a los destinatarios de los avisos.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import config

# trabajo -> (cada cuántas horas como máximo, qué se dice si falta)
TRABAJOS = {
    "backup": (36, "La copia de seguridad diaria (y su prueba de restauración)"),
    "avisos": (36, "El envío diario de recordatorios por email"),
}


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def registrar_latido(con_control, trabajo: str) -> str:
    if trabajo not in TRABAJOS:
        raise ValueError(f"Trabajo desconocido: {trabajo}")
    ts = _ahora().strftime("%Y-%m-%dT%H:%M:%SZ")
    config.set(con_control, f"latido_{trabajo}", ts)
    return ts


def estado(con_control, ahora: datetime | None = None) -> list[dict]:
    """Un renglón por trabajo: último latido, horas desde entonces y si está bien.
    ok=None = todavía no hay datos (recién instalado: no se alarma)."""
    ahora = ahora or _ahora()
    filas = []
    for trabajo, (max_h, que) in TRABAJOS.items():
        if trabajo == "avisos" and config.get(con_control, "avisos_email_activo") != "1":
            continue        # recordatorios apagados: no se espera que corran
        ultimo = config.get(con_control, f"latido_{trabajo}")
        horas = ok = None
        if ultimo:
            try:
                t = datetime.strptime(ultimo, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                horas = round((ahora - t).total_seconds() / 3600, 1)
                ok = horas <= max_h
            except ValueError:
                ok = False
        texto = ("Todavía no corrió nunca (o no tiene el token configurado)" if ok is None
                 else f"{que} no corre desde hace {horas:.0f} horas" if not ok
                 else f"Corrió hace {horas:.0f} horas")
        filas.append({"trabajo": trabajo, "ultimo": ultimo, "horas": horas, "ok": ok,
                      "max_horas": max_h, "texto": texto})
    return filas


def problemas(con_control, ahora: datetime | None = None) -> list[str]:
    return [f["texto"] for f in estado(con_control, ahora) if f["ok"] is False]


def alertar(con_control, ahora: datetime | None = None) -> dict:
    """Si hay problemas, manda UN correo por día (no lanza nunca)."""
    from . import notificaciones
    probs = problemas(con_control, ahora)
    if not probs:
        return {"enviado": False, "motivo": "Sin problemas"}
    hoy = (ahora or _ahora()).strftime("%Y-%m-%d")
    if config.get(con_control, "salud_alerta_ultimo_envio") == hoy:
        return {"enviado": False, "motivo": "Ya se avisó hoy"}
    items = "".join(f"<li>{p}</li>" for p in probs)
    r = notificaciones.enviar_correo(
        con_control, "Aranduka · ⚠ un trabajo diario no está corriendo",
        f"<p>Revisá la pestaña <b>Actions</b> del repositorio de GitHub:</p><ul>{items}</ul>"
        "<p>Si GitHub Actions está frenado (facturación, cuenta), el backup no se está haciendo.</p>")
    if r.get("enviado"):
        config.set(con_control, "salud_alerta_ultimo_envio", hoy)
    return r
