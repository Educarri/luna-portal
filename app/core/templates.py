from fastapi.templating import Jinja2Templates

from app.core.config import BASE_DIR
from app.services.simulador import formatear_pesos

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.autoescape = True  # nunca desactivar: los datos los carga el público
templates.env.filters["pesos"] = formatear_pesos
def contexto_sesion(activa) -> dict:
    """Lo que base.html necesita para el encabezado: usuario logueado y token CSRF."""
    if activa is None:
        return {"usuario": None, "csrf": None}
    return {"usuario": activa.usuario, "csrf": activa.sesion.csrf_token}


templates.env.filters["porcentaje"] = lambda fraccion: f"{fraccion * 100:.2f}".replace(".", ",") + " %"
