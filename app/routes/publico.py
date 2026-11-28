"""
Páginas públicas: inicio y simulador (no requieren login).
El simulador no guarda nada ni recibe datos personales: solo monto y cuotas.
"""
import re
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlalchemy.orm import Session

from app.core.config import CUOTAS_PERMITIDAS, SIM_MONTO_MAX, SIM_MONTO_MIN, TERMINOS_VERSION
from app.core.limites import limitar_por_ip
from app.core.deps import sesion_opcional
from app.core.templates import contexto_sesion, templates
from app.db.session import get_db
from app.services.sesiones import SesionActiva
from app.services.simulador import SimulacionInvalida, parsear_monto, simular
from app.services.tarifas import tarifa_vigente

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def inicio(request: Request, activa: SesionActiva | None = Depends(sesion_opcional)):
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            **contexto_sesion(activa),
            "cuotas_permitidas": CUOTAS_PERMITIDAS,
            "monto_min": SIM_MONTO_MIN,
            "monto_max": SIM_MONTO_MAX,
        },
    )


@router.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def robots():
    # Piloto cerrado: que ningún buscador indexe el portal.
    return "User-agent: *" + chr(10) + "Disallow: /" + chr(10)


@router.get("/terminos", response_class=HTMLResponse)
def terminos(request: Request, activa: SesionActiva | None = Depends(sesion_opcional)):
    return templates.TemplateResponse(
        request, "terminos.html", {**contexto_sesion(activa), "version": TERMINOS_VERSION}
    )


@router.get(
    "/simular",
    response_class=HTMLResponse,
    dependencies=[Depends(limitar_por_ip("simular", 60, 60))],
)
def simular_fragmento(
    request: Request,
    efectivo: str = Query("", max_length=20),
    cuotas: str = Query("", max_length=3),
    db: Session = Depends(get_db),
):
    """Devuelve el fragmento HTML del resultado (lo pide HTMX desde el formulario)."""
    contexto: dict = {}
    try:
        monto = parsear_monto(efectivo)
        if not re.fullmatch(r"[0-9]{1,2}", cuotas):
            raise SimulacionInvalida("Elegí una cantidad de cuotas.")
        n = int(cuotas)
        if n not in CUOTAS_PERMITIDAS:
            raise SimulacionInvalida("Elegí una cantidad de cuotas válida.")
        tarifa = tarifa_vigente(db, n)
        if tarifa is None:
            raise SimulacionInvalida("Por ahora no hay tarifas cargadas para esa opción. Probá más tarde.")
        contexto["sim"] = simular(monto, n, Decimal(tarifa.comision_mp), Decimal(tarifa.margen))
    except SimulacionInvalida as exc:
        contexto["error"] = str(exc)
    return templates.TemplateResponse(request, "_resultado.html", contexto)
