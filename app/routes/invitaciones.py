"""
Links de invitación del lado del cliente.

`GET /invitacion/<token>` muestra SIEMPRE la misma página ("entrá con Google para continuar"), sea el token
válido o no: no consume nada (WhatsApp abre el link para la vista previa) y no le dice a nadie sin cuenta si
un link sirve. El resultado se revela después del login, atado a una cuenta (así un reuso queda registrado).
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.deps import sesion_opcional, verificar_csrf
from app.core.limites import ip_cliente, limitar_por_ip
from app.core.templates import contexto_sesion, templates
from app.db.session import get_db
from app.services.invitaciones import ResultadoUso, hash_token, usar_invitacion
from app.services.sesiones import SesionActiva

router = APIRouter()

CLAVE_SESION = "invitacion"  # en la cookie temporal del flujo OAuth: solo el hash del token
DESTINOS = {
    ResultadoUso.USADA: "/mis-solicitudes?aviso=habilitada",
    ResultadoUso.YA_HABILITADA: "/mis-solicitudes?aviso=ya_habilitada",
    ResultadoUso.NO_VALIDA: "/invitacion-no-valida",
}
_limite = [Depends(limitar_por_ip("invitacion", 20, 600))]


def destino_tras_usar(resultado: ResultadoUso) -> str:
    return DESTINOS[resultado]


@router.get("/invitacion-no-valida", response_class=HTMLResponse)
def no_valida(request: Request, activa: SesionActiva | None = Depends(sesion_opcional)):
    return templates.TemplateResponse(request, "invitacion_no_valida.html", contexto_sesion(activa))


@router.get("/invitacion/{token}", response_class=HTMLResponse, dependencies=_limite)
def abrir(request: Request, token: str, activa: SesionActiva | None = Depends(sesion_opcional)):
    token = token[:120]
    if activa is None:
        # El callback de Google lo lee después del login (la cookie temporal dura 10 minutos).
        request.session[CLAVE_SESION] = hash_token(token)
    return templates.TemplateResponse(request, "invitacion.html", {**contexto_sesion(activa), "token": token})


@router.post("/invitacion/{token}", dependencies=_limite)
def usar_con_sesion(
    request: Request,
    token: str,
    activa: SesionActiva = Depends(verificar_csrf),
    db: Session = Depends(get_db),
):
    resultado = usar_invitacion(db, hash_token(token[:120]), activa.usuario, ip_cliente(request))
    return RedirectResponse(destino_tras_usar(resultado), status_code=303)
