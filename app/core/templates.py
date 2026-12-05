from datetime import datetime, timezone

from fastapi.templating import Jinja2Templates

from app.core.config import BASE_DIR, ZONA_HORARIA
from app.services.simulador import formatear_pesos

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.autoescape = True  # nunca desactivar: los datos los carga el público
templates.env.filters["pesos"] = formatear_pesos


def _fecha(dt: datetime) -> str:
    """dd/mm/aaaa en hora argentina (en la base todo está en UTC)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ZONA_HORARIA).strftime("%d/%m/%Y")


templates.env.filters["fecha"] = _fecha


def _enmascarar(valor) -> str:
    """Muestra solo los últimos 4 caracteres: "30123456" → "***3456"."""
    return "***" + str(valor or "")[-4:]


templates.env.filters["enmascarar"] = _enmascarar


def _fecha_iso(texto: str) -> str:
    """"1985-06-15" → "15/06/1985" (fechas guardadas como texto ISO, por ejemplo la de nacimiento)."""
    try:
        anio, mes, dia = str(texto).split("-")
        return f"{dia}/{mes}/{anio}"
    except ValueError:
        return str(texto)


templates.env.filters["fecha_iso"] = _fecha_iso


def contexto_sesion(activa) -> dict:
    """Lo que base.html necesita para el encabezado: usuario logueado y token CSRF."""
    if activa is None:
        return {"usuario": None, "csrf": None, "es_admin": False}
    return {"usuario": activa.usuario, "csrf": activa.sesion.csrf_token, "es_admin": activa.sesion.es_admin}


def contexto_admin(activa, db, seccion: str) -> dict:
    """Lo que admin/base_admin.html necesita: lo de contexto_sesion más la sección activa del menú y su contador."""
    from app.services.bandeja import pendientes_de_revisar  # import tardío: evita ciclos con los servicios

    return {**contexto_sesion(activa), "seccion": seccion, "nav_pendientes": pendientes_de_revisar(db)}


def _hace(dt: datetime) -> str:
    from app.services.bandeja import hace

    return hace(dt)


templates.env.filters["hace"] = _hace
templates.env.filters["porcentaje"] = lambda fraccion: f"{fraccion * 100:.2f}".replace(".", ",") + " %"
