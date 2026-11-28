"""
Panel de Luna (/admin). Acceso solo con una sesión de admin:
- creada por /admin/login (OIDC con max_age, `auth_time` reciente y `sub` en ADMIN_SUBS),
- con duración corta (SESION_ADMIN_INACTIVIDAD / SESION_ADMIN_ABSOLUTA),
- y con el `sub` todavía en la allowlist en cada request.
Toda acción que cambia algo queda en `auditoria`.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.config import ADMIN_AUTH_MAX_EDAD, GOOGLE_REDIRECT_URI
from app.core.deps import es_sesion_admin, sesion_opcional
from app.core.limites import limitar_por_ip
from app.core.templates import contexto_sesion, templates
from app.routes.auth import oauth
from app.services.sesiones import SesionActiva

router = APIRouter(prefix="/admin")


def admin_o_login(activa: SesionActiva | None) -> RedirectResponse | None:
    """Para las páginas GET: sin sesión de admin → al login del panel; admin dado de baja → 403."""
    if es_sesion_admin(activa):
        return None
    if activa is not None and activa.sesion.es_admin:
        raise HTTPException(status_code=403, detail="No tenés acceso a esta sección.")
    return RedirectResponse("/admin/login", status_code=303)


@router.get("/login", dependencies=[Depends(limitar_por_ip("login-admin", 20, 600))])
async def login_admin(request: Request):
    request.session["modo"] = "admin"
    # max_age: Google vuelve a pedir la contraseña si el último login tiene más de 12 h (y devuelve auth_time).
    return await oauth.google.authorize_redirect(
        request, GOOGLE_REDIRECT_URI, prompt="select_account", max_age=int(ADMIN_AUTH_MAX_EDAD.total_seconds())
    )


@router.get("", response_class=HTMLResponse)
def panel(request: Request, activa: SesionActiva | None = Depends(sesion_opcional)):
    if (ir := admin_o_login(activa)) is not None:
        return ir
    return templates.TemplateResponse(request, "admin/panel.html", contexto_sesion(activa))
