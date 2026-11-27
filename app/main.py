from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.core.config import BASE_DIR, ES_PROD
from app.core.security import HeadersSeguridadMiddleware
from app.routes import publico

app = FastAPI(
    title="Luna Servicios — Portal",
    # Sin documentación interactiva en producción.
    docs_url=None if ES_PROD else "/docs",
    redoc_url=None,
    openapi_url=None if ES_PROD else "/openapi.json",
)
app.add_middleware(HeadersSeguridadMiddleware)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(publico.router)


@app.get("/salud", include_in_schema=False)
def salud():
    return {"ok": True}
