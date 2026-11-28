"""
Logging de producción: el access log de uvicorn nunca muestra el token de un link de invitación.

uvicorn arma sus handlers ANTES de importar la app, así que el filtro se registra en `logging.json`
(`uvicorn ... --log-config logging.json`), no con addFilter al arrancar.
"""
import logging
import re

_RUTA_INVITACION = re.compile(r"^/invitacion/[^/?#]+")
REEMPLAZO = "/invitacion/[token]"


def tapar_token(ruta: str) -> str:
    return _RUTA_INVITACION.sub(REEMPLAZO, ruta)


class TaparTokenInvitacion(logging.Filter):
    """En `uvicorn.access`, record.args = (cliente, método, ruta completa, versión http, status)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            args[2] = tapar_token(str(args[2]))
            record.args = tuple(args)
        return True
