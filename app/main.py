from http import HTTPStatus

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.core.config import BASE_DIR, ES_PROD, SECRET_KEY
from app.core.security import HeadersSeguridadMiddleware
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.core.templates import contexto_sesion, templates
from app.routes import admin, admin_solicitudes, auth, invitaciones, publico, solicitudes

app = FastAPI(
    title="Luna Servicios — Portal",
    # Sin documentación interactiva en producción.
    docs_url=None if ES_PROD else "/docs",
    redoc_url=None,
    openapi_url=None if ES_PROD else "/openapi.json",
)
app.add_middleware(HeadersSeguridadMiddleware)
# Cookie firmada y TEMPORAL solo para el flujo OAuth (state, nonce, PKCE). La sesión del usuario
# NO vive acá: vive en la base (ver app/services/sesiones.py).
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    # En producción con prefijo __Host-: un subdominio no puede plantar una cookie propia (fijación).
    session_cookie="__Host-luna_oauth" if ES_PROD else "luna_oauth",
    max_age=600,
    same_site="lax",
    https_only=ES_PROD,
)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(publico.router)
app.include_router(auth.router)
app.include_router(solicitudes.router)
app.include_router(admin.router)
app.include_router(admin_solicitudes.router)
app.include_router(invitaciones.router)

TITULOS_ERROR = {
    401: "Tenés que iniciar sesión",
    403: "No pudimos procesar el pedido",
    404: "No encontramos esa página",
    429: "Demasiados intentos",
}


def _frase(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return ""


@app.exception_handler(HTTPException)
async def error_http(request: Request, exc: HTTPException):
    """Páginas de error amables para el navegador; JSON para el resto (API)."""
    if "text/html" not in request.headers.get("accept", ""):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            **contexto_sesion(getattr(request.state, "sesion_activa", None)),
            "titulo": TITULOS_ERROR.get(exc.status_code, "Algo salió mal"),
            # El detalle por defecto de Starlette ("Not Found", "Method Not Allowed") está en inglés: no se muestra.
            "mensaje": exc.detail if isinstance(exc.detail, str) and exc.detail != _frase(exc.status_code) else "",
            "status": exc.status_code,
            "login": "/admin/login" if request.url.path.startswith("/admin") else "/auth/login",
        },
        status_code=exc.status_code,
    )


@app.get("/salud", include_in_schema=False)
def salud():
    return {"ok": True}
