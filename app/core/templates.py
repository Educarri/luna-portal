from fastapi.templating import Jinja2Templates

from app.core.config import BASE_DIR
from app.services.simulador import formatear_pesos

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.autoescape = True  # nunca desactivar: los datos los carga el público
templates.env.filters["pesos"] = formatear_pesos
templates.env.filters["porcentaje"] = lambda fraccion: f"{fraccion * 100:.2f}".replace(".", ",") + " %"
