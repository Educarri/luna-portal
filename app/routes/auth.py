"""
Login con Google (OpenID Connect, Authorization Code + PKCE).

Authlib valida en el callback: `state`, PKCE, firma del id_token contra el JWKS de Google,
`aud`, `exp`/`iat` y `nonce`. Acá se agrega: `iss` de Google y `email_verified`.
Nunca se loguean tokens ni datos del usuario.
"""
import logging

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import (
    COOKIE_SESION,
    ES_PROD,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    GOOGLE_ISSUERS,
    GOOGLE_REDIRECT_URI,
    SESION_ABSOLUTA,
)
from app.core.deps import verificar_csrf
from app.core.limites import limitar_por_ip
from app.core.templates import templates
from app.db.session import get_db
from app.models.usuario import Usuario
from app.services.sesiones import SesionActiva, ahora, crear_sesion, revocar_sesion

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth")

oauth = OAuth()
oauth.register(
    name="google",
    client_id=GOOGLE_CLIENT_ID,
    client_secret=GOOGLE_CLIENT_SECRET,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
)


def _error(request: Request, mensaje: str, status: int = 400):
    return templates.TemplateResponse(request, "error_login.html", {"mensaje": mensaje}, status_code=status)


def destino_seguro(siguiente: str | None) -> str:
    """Solo rutas internas conocidas (evita redirecciones abiertas a otros sitios)."""
    if (
        siguiente
        and len(siguiente) <= 300
        and siguiente.startswith(("/solicitud/", "/mis-solicitudes"))
        and "\\" not in siguiente
        and "//" not in siguiente
    ):
        return siguiente
    return "/"


@router.get("/login", dependencies=[Depends(limitar_por_ip("login", 20, 600))])
async def login(request: Request, siguiente: str = ""):
    request.session["siguiente"] = destino_seguro(siguiente)
    return await oauth.google.authorize_redirect(request, GOOGLE_REDIRECT_URI, prompt="select_account")


@router.get("/callback", dependencies=[Depends(limitar_por_ip("callback", 20, 600))])
async def callback(request: Request, db: Session = Depends(get_db)):
    if request.query_params.get("error"):
        # El usuario canceló o Google rechazó el pedido.
        return _error(request, "No se completó el inicio de sesión con Google.")
    try:
        token = await oauth.google.authorize_access_token(request)
    except OAuthError as exc:
        log.warning("OIDC: callback rechazado (%s)", exc.error)
        return _error(request, "No pudimos validar el inicio de sesión. Intentá de nuevo.")

    datos = token.get("userinfo") or {}
    if datos.get("iss") not in GOOGLE_ISSUERS or not datos.get("sub"):
        log.warning("OIDC: id_token con emisor o sub inválido")
        return _error(request, "No pudimos validar el inicio de sesión. Intentá de nuevo.")
    if datos.get("email_verified") is not True or not datos.get("email"):
        return _error(request, "Tu cuenta de Google no tiene el email verificado.", status=403)

    usuario = db.scalars(select(Usuario).where(Usuario.google_sub == datos["sub"])).first()
    if usuario is None:
        usuario = Usuario(google_sub=datos["sub"], email="", nombre="")
        db.add(usuario)
    usuario.email = datos["email"][:320]
    usuario.nombre = (datos.get("name") or "")[:200]
    usuario.ultimo_login = ahora()
    db.commit()

    # Siempre sesión nueva; la anterior (si había) se revoca.
    revocar_sesion(db, request.cookies.get(COOKIE_SESION))
    siguiente = destino_seguro(request.session.get("siguiente"))
    request.session.clear()
    nuevo_token = crear_sesion(db, usuario)

    respuesta = RedirectResponse(siguiente, status_code=303)
    respuesta.set_cookie(
        COOKIE_SESION,
        nuevo_token,
        max_age=int(SESION_ABSOLUTA.total_seconds()),
        httponly=True,
        secure=ES_PROD,
        samesite="lax",
        path="/",
    )
    return respuesta


@router.post("/logout")
def logout(request: Request, activa: SesionActiva = Depends(verificar_csrf), db: Session = Depends(get_db)):
    revocar_sesion(db, request.cookies.get(COOKIE_SESION))
    respuesta = RedirectResponse("/", status_code=303)
    respuesta.delete_cookie(COOKIE_SESION, path="/", httponly=True, secure=ES_PROD, samesite="lax")
    return respuesta
