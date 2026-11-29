"""
Avisos por mail a Luna (SMTP genérico).

- Nunca llevan datos personales: solo el ID de la solicitud y el link al panel, o una cantidad.
- Se mandan en segundo plano (BackgroundTasks): el cliente no espera y, si el mail falla, la solicitud ya quedó.
- Un fallo se registra en el log sin datos (solo el tipo de error). Sin SMTP_HOST no se manda nada (desarrollo).
"""
import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.core import config

log = logging.getLogger(__name__)


def mail_configurado() -> bool:
    return bool(config.SMTP_HOST and config.MAIL_AVISOS_PARA and config.SMTP_REMITENTE)


def _enviar(asunto: str, cuerpo: str) -> bool:
    if not mail_configurado():
        log.info("mail: SMTP sin configurar, aviso omitido")
        return False
    mensaje = EmailMessage()
    mensaje["Subject"] = asunto
    mensaje["From"] = config.SMTP_REMITENTE
    mensaje["To"] = config.MAIL_AVISOS_PARA
    mensaje.set_content(cuerpo)
    contexto = ssl.create_default_context()
    try:
        if config.SMTP_SSL:
            servidor = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PUERTO, timeout=15, context=contexto)
        else:
            servidor = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PUERTO, timeout=15)
        with servidor:
            if not config.SMTP_SSL:
                servidor.starttls(context=contexto)
            if config.SMTP_USUARIO:
                servidor.login(config.SMTP_USUARIO, config.SMTP_CLAVE)
            servidor.send_message(mensaje)
    except Exception as exc:  # noqa: BLE001 — un aviso que falla no puede tirar abajo nada
        log.warning("mail: no se pudo enviar el aviso (%s)", type(exc).__name__)
        return False
    return True


def aviso_solicitud_nueva(solicitud_id) -> bool:
    return _enviar(
        "Luna Servicios: entró una solicitud nueva",
        f"""Entró una solicitud nueva en el portal.

ID: {solicitud_id}
Revisala en el panel: {config.BASE_URL}/admin/solicitudes/{solicitud_id}

Este mail no incluye datos personales: están solo en el panel.
""",
    )


def aviso_limite_diario(cantidad: int) -> bool:
    return _enviar(
        "Luna Servicios: se alcanzó el límite diario de solicitudes",
        f"""Hoy entraron {cantidad} solicitudes nuevas y se alcanzó el límite diario.
Hasta mañana, el portal no toma solicitudes nuevas.

Podés cambiar el límite en {config.BASE_URL}/admin/configuracion
""",
    )
