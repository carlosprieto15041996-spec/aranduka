"""Envío de los avisos de vencimiento por correo (SMTP).

La configuración vive en la base de **control** (parámetros `smtp_*` y
`avisos_email_*`). Si no está configurado, `enviar_avisos` no hace nada y lo
informa; nunca falla el resto del sistema por esto.
"""
from __future__ import annotations

import smtplib
from email.mime.text import MIMEText

from . import config, estudio

_URG = {3: "🔴", 2: "🟠", 1: "⚪"}


def _cuerpo(av: dict) -> tuple[str, str]:
    lineas = [f"Aranduka — vencimientos y pendientes ({av['hoy']})", ""]
    if not av["avisos"]:
        lineas.append("Todo al día. No hay avisos.")
    else:
        for a in av["avisos"]:
            lineas.append(f"{_URG.get(a['urgencia'], '')} {a['cliente']} — {a['texto']}")
    texto = "\n".join(lineas)

    html_filas = "".join(
        f"<tr><td>{a['cliente']}</td><td>{a['texto']}</td>"
        f"<td>{a['fecha'] or ''}</td></tr>" for a in av["avisos"])
    html = (
        f"<h3>Aranduka — vencimientos y pendientes ({av['hoy']})</h3>"
        + (f"<p><b>{av['total']}</b> aviso(s), <b>{av['criticos']}</b> crítico(s).</p>"
           f"<table border='1' cellpadding='6' cellspacing='0'>"
           f"<tr><th>Cliente</th><th>Aviso</th><th>Fecha</th></tr>{html_filas}</table>"
           if av["avisos"] else "<p>Todo al día. No hay avisos.</p>"))
    return texto, html


def config_smtp(con_control) -> dict:
    c = config.get_muchos(con_control, (
        "smtp_host", "smtp_port", "smtp_user", "smtp_pass", "smtp_from",
        "smtp_tls", "avisos_email_a", "avisos_email_activo"))
    return c


def destinatarios_de(c: dict) -> list[str]:
    return [x.strip() for x in str(c.get("avisos_email_a") or "").replace(";", ",").split(",")
            if x.strip()]


def _smtp_enviar(c: dict, destinatarios: list[str], msg) -> None:
    puerto = int(c.get("smtp_port") or (465 if c.get("smtp_tls") == "ssl" else 587))
    if c.get("smtp_tls") == "ssl":
        srv = smtplib.SMTP_SSL(c["smtp_host"], puerto, timeout=15)
    else:
        srv = smtplib.SMTP(c["smtp_host"], puerto, timeout=15)
        if c.get("smtp_tls") != "no":
            srv.starttls()
    with srv:
        if c.get("smtp_user"):
            srv.login(c["smtp_user"], c.get("smtp_pass") or "")
        srv.sendmail(c["smtp_from"], destinatarios, msg.as_string())


def enviar_correo(con_control, asunto: str, html: str) -> dict:
    """Manda un correo a los destinatarios de los avisos (para alertas del sistema).
    No lanza: devuelve {"enviado": bool, "motivo"?}."""
    c = config_smtp(con_control)
    destinatarios = destinatarios_de(c)
    faltan = [k for k in ("smtp_host", "smtp_from") if not c.get(k)] + ([] if destinatarios else ["avisos_email_a"])
    if faltan:
        return {"enviado": False, "motivo": f"Falta configurar: {', '.join(faltan)}"}
    msg = MIMEText(html, "html", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = asunto, c["smtp_from"], ", ".join(destinatarios)
    try:
        _smtp_enviar(c, destinatarios, msg)
    except Exception as e:  # noqa: BLE001
        return {"enviado": False, "motivo": f"Error SMTP: {e}"}
    return {"enviado": True, "a": destinatarios}


def enviar_avisos(con_control, *, forzar: bool = False) -> dict:
    """Arma el resumen de avisos y lo manda por correo. `forzar` ignora el flag
    de activación (para el botón de prueba)."""
    c = config_smtp(con_control)
    if not forzar and c.get("avisos_email_activo") != "1":
        return {"enviado": False, "motivo": "Los recordatorios por email están desactivados"}
    faltan = [k for k in ("smtp_host", "smtp_from", "avisos_email_a") if not c.get(k)]
    if faltan:
        return {"enviado": False, "motivo": f"Falta configurar: {', '.join(faltan)}"}

    av = estudio.avisos(con_control)
    if not forzar and not av["avisos"]:
        return {"enviado": False, "motivo": "No hay avisos que enviar", "avisos": 0}
    if not forzar and config.get(con_control, "avisos_email_ultimo_envio") == av["hoy"]:
        # idempotencia: nada impide que un cron duplicado o un reintento del
        # mismo día dispare enviar_avisos() dos veces -- sin esto, el mismo
        # resumen de vencimientos se manda dos veces el mismo día.
        return {"enviado": False, "motivo": "Ya se envió el resumen de avisos hoy",
                "avisos": av["total"]}

    texto, html = _cuerpo(av)
    destinatarios = destinatarios_de(c)
    msg = MIMEText(html, "html", "utf-8")
    msg["Subject"] = f"Aranduka · {av['total']} vencimiento(s)" + (
        f" — {av['criticos']} crítico(s)" if av["criticos"] else "")
    msg["From"] = c["smtp_from"]
    msg["To"] = ", ".join(destinatarios)

    try:
        _smtp_enviar(c, destinatarios, msg)
    except Exception as e:  # noqa: BLE001
        return {"enviado": False, "motivo": f"Error SMTP: {e}"}

    config.set(con_control, "avisos_email_ultimo_envio", av["hoy"])
    con_control.commit()
    return {"enviado": True, "a": destinatarios, "avisos": av["total"],
            "criticos": av["criticos"]}
