"""
Login con Google (OpenID Connect, Authorization Code + PKCE).

Authlib valida en el callback: `state`, PKCE, firma del id_token contra el JWKS de Google,
`aud`, `exp`/`iat` y `nonce`. Acá se agrega: `iss` de Google y `email_verified`.
Para /admin (modo "admin", iniciado en /admin/login): `sub` en la allowlist. Google no informa `auth_time` (no está en
sus claims_supported): si algún día llega, tiene que ser reciente; si no llega, se acepta y la protección
queda en la allowlist, la verificación en 2 pasos de la cuenta de Luna y la sesión corta del panel.
Nunca se loguean tokens ni datos del usuario.
"""
import logging
from datetime import datetime, timezone

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import (
    ADMIN_AUTH_MAX_EDAD,
    ADMIN_SUBS,
    COOKIE_SESION,
    ES_PROD,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    GOOGLE_ISSUERS,
    GOOGLE_REDIRECT_URI,
)
from app.core.deps import verificar_csrf
from app.core.limites import limitar_por_ip
from app.core.templates import templates
from app.db.session import get_db
from app.models.usuario import Usuario
from app.routes.invitaciones import CLAVE_SESION as CLAVE_INVITACION
from app.services.auditoria import auditar
from app.services.sesiones import SesionActiva, ahora, crear_sesion, duracion_absoluta, revocar_sesion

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


def auth_time_reciente(valor) -> datetime | None:
    """`auth_time` del id_token (segundos epoch) si es de hace ADMIN_AUTH_MAX_EDAD o menos (1 min de tolerancia)."""
    if isinstance(valor, bool) or not isinstance(valor, int):
        return None
    edad = ahora().timestamp() - valor
    if not -60 <= edad <= ADMIN_AUTH_MAX_EDAD.total_seconds():
        return None
    return datetime.fromtimestamp(valor, tz=timezone.utc)


def destino_seguro(siguiente: str | None) -> str:
    """Solo rutas internas conocidas (evita redirecciones abiertas a otros sitios)."""
    if siguiente == "/invitacion":
        return siguiente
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
    request.session["modo"] = "cliente"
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

    # Modo admin solo si ESTE callback corresponde al flujo que empezó /admin/login (mismo `state`): un
    # /admin/login abierto en otra pestaña no convierte en admin un login de cliente que estaba en curso.
    estado_admin = request.session.get("admin_state")
    es_admin = (request.session.get("modo") == "admin" and isinstance(estado_admin, str)
                and request.query_params.get("state") == estado_admin)
    auth_time = None
    if es_admin:
        # Se verifica antes de crear o tocar nada: una cuenta fuera de la allowlist no deja rastro.
        if datos["sub"] not in ADMIN_SUBS:
            log.warning("admin: login con una cuenta fuera de la allowlist")
            auditar(db, None, "admin_login_rechazado", motivo="fuera_de_allowlist")
            db.commit()
            request.session.clear()
            return _error(request, "Esta cuenta no tiene acceso al panel.", status=403)
        valor_auth_time = datos.get("auth_time")
        auth_time = auth_time_reciente(valor_auth_time)
        if valor_auth_time is not None and auth_time is None:
            log.warning("admin: auth_time inválido o viejo")
            auditar(db, None, "admin_login_rechazado", motivo="auth_time")
            db.commit()
            request.session.clear()
            return _error(request, "Por seguridad, volvé a ingresar tu contraseña de Google.", status=403)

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
    siguiente = "/admin" if es_admin else destino_seguro(request.session.get("siguiente"))
    invitacion_pendiente = request.session.get(CLAVE_INVITACION)
    request.session.clear()
    if not es_admin and invitacion_pendiente is not None and siguiente == "/invitacion":
        # Vino desde la página de la invitación: NO se consume acá. Vuelve a /invitacion, donde la persona confirma
        # con qué cuenta la usa. Un login que no empezó en la invitación descarta el pendiente.
        request.session[CLAVE_INVITACION] = invitacion_pendiente
    if es_admin:
        auditar(db, usuario, "admin_login")  # se guarda en el mismo commit que la sesión
    nuevo_token = crear_sesion(db, usuario, es_admin=es_admin, auth_time=auth_time)

    respuesta = RedirectResponse(siguiente, status_code=303)
    respuesta.set_cookie(
        COOKIE_SESION,
        nuevo_token,
        max_age=int(duracion_absoluta(es_admin).total_seconds()),
        httponly=True,
        secure=ES_PROD,
        samesite="lax",
        path="/",
    )
    return respuesta


@router.post("/logout")
def logout(request: Request, activa: SesionActiva = Depends(verificar_csrf), db: Session = Depends(get_db)):
    if activa.sesion.es_admin:
        auditar(db, activa.usuario, "admin_logout")  # se guarda con el commit de revocar_sesion
    revocar_sesion(db, request.cookies.get(COOKIE_SESION))
    request.session.pop(CLAVE_INVITACION, None)
    respuesta = RedirectResponse("/", status_code=303)
    respuesta.delete_cookie(COOKIE_SESION, path="/", httponly=True, secure=ES_PROD, samesite="lax")
    # "Atrás" no vuelve a mostrar el panel ni datos personales en la PC de Luna.
    respuesta.headers["Clear-Site-Data"] = '"cache"'
    return respuesta
