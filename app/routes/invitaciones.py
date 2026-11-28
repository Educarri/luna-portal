"""
Links de invitación del lado del cliente.

1. `GET /invitacion/<token>`: guarda el HASH del token (con su hora) en la cookie temporal firmada y redirige a
   `/invitacion`, así el token sale de la barra del navegador, del historial y de los formularios. Es igual para
   cualquier token: no consume nada (WhatsApp abre el link para la vista previa) ni dice si sirve.
2. `GET /invitacion`: sin sesión → "Entrar con Google" (vuelve acá); con sesión → "Vas a habilitar la cuenta X".
3. `POST /invitacion` (CSRF): recién ahí se consume, y el resultado se revela atado a una cuenta.

Nunca se consume sola en el login: si alguien abrió su link en un navegador ajeno, la próxima persona que entre
ahí ve la confirmación con SU cuenta y puede no aceptarla. El hash pendiente vence a los 10 minutos.
"""
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.deps import sesion_opcional, verificar_csrf
from app.core.limites import ip_cliente, limitar_por_ip
from app.core.templates import contexto_sesion, templates
from app.db.session import get_db
from app.services.invitaciones import ResultadoUso, hash_token, usar_invitacion
from app.services.sesiones import SesionActiva

router = APIRouter()

CLAVE_SESION = "invitacion"  # en la cookie temporal del flujo OAuth: {"h": hash del token, "t": epoch}
VIGENCIA_PENDIENTE_S = 600
DESTINOS = {
    ResultadoUso.USADA: "/mis-solicitudes?aviso=habilitada",
    ResultadoUso.YA_HABILITADA: "/mis-solicitudes?aviso=ya_habilitada",
    ResultadoUso.NO_VALIDA: "/invitacion-no-valida",
}
_limite = [Depends(limitar_por_ip("invitacion", 20, 600))]


def invitacion_pendiente(request: Request) -> str | None:
    """Hash del token abierto hace 10 minutos o menos (la cookie se renueva sola: por eso la hora propia)."""
    valor = request.session.get(CLAVE_SESION)
    if not isinstance(valor, dict) or not isinstance(valor.get("h"), str) or not isinstance(valor.get("t"), int):
        return None
    if not 0 <= time.time() - valor["t"] <= VIGENCIA_PENDIENTE_S:
        request.session.pop(CLAVE_SESION, None)
        return None
    return valor["h"]


def _no_es_admin(activa: SesionActiva | None) -> None:
    # La sesión del panel no se usa como cliente: no mezcla roles ni ensucia la auditoría.
    if activa is not None and activa.sesion.es_admin:
        raise HTTPException(status_code=403, detail="Salí del panel para usar una invitación.")


@router.get("/invitacion-no-valida", response_class=HTMLResponse)
def no_valida(request: Request, activa: SesionActiva | None = Depends(sesion_opcional)):
    return templates.TemplateResponse(request, "invitacion_no_valida.html", contexto_sesion(activa))


@router.get("/invitacion/{token}", dependencies=_limite)
def abrir(request: Request, token: str):
    request.session[CLAVE_SESION] = {"h": hash_token(token[:120]), "t": int(time.time())}
    return RedirectResponse("/invitacion", status_code=303)


@router.get("/invitacion", response_class=HTMLResponse)
def confirmar(request: Request, activa: SesionActiva | None = Depends(sesion_opcional)):
    _no_es_admin(activa)
    if invitacion_pendiente(request) is None:
        return RedirectResponse("/invitacion-no-valida", status_code=303)
    return templates.TemplateResponse(request, "invitacion.html", contexto_sesion(activa))


@router.post("/invitacion/descartar")
def descartar(request: Request, activa: SesionActiva = Depends(verificar_csrf)):
    """"No es para mí": borra el link pendiente sin usarlo."""
    request.session.pop(CLAVE_SESION, None)
    return RedirectResponse("/", status_code=303)


@router.post("/invitacion", dependencies=_limite)
def usar(request: Request, activa: SesionActiva = Depends(verificar_csrf), db: Session = Depends(get_db)):
    _no_es_admin(activa)
    token_hash = invitacion_pendiente(request)
    request.session.pop(CLAVE_SESION, None)
    if token_hash is None:
        return RedirectResponse(DESTINOS[ResultadoUso.NO_VALIDA], status_code=303)
    resultado = usar_invitacion(db, token_hash, activa.usuario, ip_cliente(request))
    return RedirectResponse(DESTINOS[resultado], status_code=303)
