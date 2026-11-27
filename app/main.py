from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.core.config import BASE_DIR, ES_PROD, SECRET_KEY
from app.core.security import HeadersSeguridadMiddleware
from app.routes import auth, publico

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
    session_cookie="luna_oauth",
    max_age=600,
    same_site="lax",
    https_only=ES_PROD,
)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(publico.router)
app.include_router(auth.router)


@app.get("/salud", include_in_schema=False)
def salud():
    return {"ok": True}
