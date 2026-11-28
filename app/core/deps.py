"""
Dependencias de FastAPI para sesión, usuario y CSRF.
"""
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.config import ADMIN_SUBS, BASE_URL, COOKIE_SESION
from app.db.session import get_db
from app.services.sesiones import SesionActiva, csrf_valido, obtener_sesion

_ORIGEN_PROPIO = "{0.scheme}://{0.netloc}".format(urlsplit(BASE_URL))


def sesion_opcional(request: Request, db: Session = Depends(get_db)) -> SesionActiva | None:
    """La sesión activa o None. Se cachea por request."""
    if not hasattr(request.state, "sesion_activa"):
        request.state.sesion_activa = obtener_sesion(db, request.cookies.get(COOKIE_SESION))
    return request.state.sesion_activa


def requerir_sesion(activa: SesionActiva | None = Depends(sesion_opcional)) -> SesionActiva:
    if activa is None:
        raise HTTPException(status_code=401, detail="Iniciá sesión para continuar.")
    return activa


def origen_valido(request: Request) -> bool:
    """Origin (o Referer si falta) tiene que ser el propio sitio."""
    origen = request.headers.get("origin")
    if origen:
        return origen == _ORIGEN_PROPIO
    referer = request.headers.get("referer")
    if referer:
        partes = urlsplit(referer)
        return f"{partes.scheme}://{partes.netloc}" == _ORIGEN_PROPIO
    return False


async def verificar_csrf(request: Request, activa: SesionActiva = Depends(requerir_sesion)) -> SesionActiva:
    """Para todo POST/PUT/DELETE con sesión: token sincronizado (form o header HTMX) + Origin propio."""
    error = HTTPException(status_code=403, detail="Solicitud no válida. Recargá la página e intentá de nuevo.")
    # Origin primero: un POST de otro sitio se rechaza sin parsear el cuerpo.
    if not origen_valido(request):
        raise error
    token = request.headers.get("x-csrf-token")
    if token is None:
        form = await request.form()
        valor = form.get("csrf_token")
        token = valor if isinstance(valor, str) else None
    if not csrf_valido(activa.sesion, token):
        raise error
    return activa


# ── /admin ────────────────────────────────────────────────────────────────
def es_sesion_admin(activa: SesionActiva | None) -> bool:
    """Sesión creada por /admin/login y `sub` todavía en la allowlist (se revisa en cada request)."""
    return activa is not None and activa.sesion.es_admin and activa.usuario.google_sub in ADMIN_SUBS


def requerir_admin(activa: SesionActiva | None = Depends(sesion_opcional)) -> SesionActiva:
    if activa is None:
        raise HTTPException(status_code=401, detail="Iniciá sesión en el panel para continuar.")
    if not es_sesion_admin(activa):
        raise HTTPException(status_code=403, detail="No tenés acceso a esta sección.")
    return activa


async def verificar_csrf_admin(activa: SesionActiva = Depends(verificar_csrf)) -> SesionActiva:
    if not es_sesion_admin(activa):
        raise HTTPException(status_code=403, detail="No tenés acceso a esta sección.")
    return activa
