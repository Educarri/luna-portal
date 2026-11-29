"""
Solicitud de adelanto ("carrito") y "Mis solicitudes". Todo requiere sesión.
"""
import re
from decimal import Decimal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.config import CUOTAS_PERMITIDAS
from app.core.deps import sesion_opcional, verificar_csrf
from app.core.limites import exigir_limite, ip_cliente, limitar_por_ip
from app.core.templates import contexto_sesion, templates
from app.db.session import get_db
from app.models.tarifa import TarjetaTarifa
from app.services.sesiones import SesionActiva
from app.services.simulador import Simulacion, SimulacionInvalida, parsear_monto, simular
from app.services.solicitudes import (
    Evidencia,
    SolicitudRechazada,
    crear_solicitud,
    mensaje_tope,
    solicitud_activa_del_usuario,
    solicitud_del_usuario,
    solicitudes_de_hoy,
    solicitudes_del_usuario,
)
from app.services.configuracion import valor as config
from app.services.intentos import registrar_intento
from app.services.mail import aviso_limite_diario, aviso_solicitud_nueva
from app.services.invitaciones import esta_habilitado
from app.services.tarifas import hoy_argentina, tarifa_vigente
from app.services.validaciones import MARCAS_TARJETA, validar_formulario

router = APIRouter()

CAMPOS_FORM = ("nombre", "apellido", "dni", "cuil", "fecha_nacimiento", "telefono", "localidad", "cbu",
               "tarjeta_marca", "tarjeta_ultimos4", "declaracion_titular", "acepta_terminos")


def _al_login(request: Request) -> RedirectResponse:
    destino = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/auth/login?siguiente={quote(destino, safe='')}", status_code=303)


def _simulacion(db: Session, efectivo: str, cuotas: str) -> tuple[Simulacion, TarjetaTarifa]:
    """Recalcula en el servidor (nunca se confía en montos que manda el navegador)."""
    monto = parsear_monto(efectivo)
    if not re.fullmatch(r"[0-9]{1,2}", cuotas) or int(cuotas) not in CUOTAS_PERMITIDAS:
        raise SimulacionInvalida("Elegí una cantidad de cuotas válida.")
    tarifa = tarifa_vigente(db, int(cuotas))
    if tarifa is None:
        raise SimulacionInvalida("Por ahora no hay tarifas cargadas para esa opción.")
    return simular(monto, int(cuotas), Decimal(tarifa.comision_mp), Decimal(tarifa.margen)), tarifa


def _render_form(request, activa, sim, valores=None, errores=None, error_general=None, status=200):
    return templates.TemplateResponse(
        request,
        "solicitud_nueva.html",
        {
            **contexto_sesion(activa),
            "sim": sim,
            "valores": valores or {},
            "errores": errores or {},
            "error_general": error_general,
            "marcas": MARCAS_TARJETA,
            "tope": activa.usuario.tope_efectivo,
            "hoy": hoy_argentina().isoformat(),
        },
        status_code=status,
    )


def _no_es_admin(activa: SesionActiva | None) -> None:
    # La sesión del panel no se usa como cliente: no mezcla roles ni ensucia la auditoría.
    if activa is not None and activa.sesion.es_admin:
        raise HTTPException(status_code=403, detail="Salí del panel para pedir un adelanto.")


def _sin_invitacion(request: Request, activa: SesionActiva, status: int = 200):
    return templates.TemplateResponse(request, "solicitud_sin_invitacion.html", contexto_sesion(activa), status_code=status)


@router.get("/solicitud/nueva", response_class=HTMLResponse)
def nueva(
    request: Request,
    efectivo: str = "",
    cuotas: str = "",
    activa: SesionActiva | None = Depends(sesion_opcional),
    db: Session = Depends(get_db),
):
    if activa is None:
        return _al_login(request)
    _no_es_admin(activa)
    if not esta_habilitado(activa.usuario):
        return _sin_invitacion(request, activa)
    if solicitud_activa_del_usuario(db, activa.usuario) is not None:
        return RedirectResponse("/mis-solicitudes?aviso=en_curso", status_code=303)
    try:
        sim, _ = _simulacion(db, efectivo[:20], cuotas[:3])
    except SimulacionInvalida:
        return RedirectResponse("/#simulador", status_code=303)
    error = None
    if sim.efectivo > activa.usuario.tope_efectivo:
        # Aviso temprano; el servidor lo vuelve a validar al enviar.
        error = mensaje_tope(activa.usuario.tope_efectivo)
    return _render_form(request, activa, sim, error_general=error)


@router.post(
    "/solicitud",
    response_class=HTMLResponse,
    dependencies=[Depends(limitar_por_ip("solicitud-ip", 30, 3600))],
)
async def enviar(
    request: Request,
    avisos: BackgroundTasks,
    activa: SesionActiva = Depends(verificar_csrf),
    db: Session = Depends(get_db),
):
    _no_es_admin(activa)
    exigir_limite(f"solicitud-usuario:{activa.usuario.id}", 20, 3600)
    if not esta_habilitado(activa.usuario):
        # La interfaz no ofrece el formulario, pero el servidor lo valida igual.
        registrar_intento(db, activa.usuario, "sin_invitacion", ip_cliente(request))
        return _sin_invitacion(request, activa, status=403)
    form = await request.form()
    valores = {c: str(form.get(c, ""))[:200] for c in CAMPOS_FORM}
    try:
        sim, tarifa = _simulacion(db, str(form.get("efectivo", ""))[:20], str(form.get("cuotas", ""))[:3])
    except SimulacionInvalida:
        return RedirectResponse("/#simulador", status_code=303)

    datos, errores = validar_formulario(valores, hoy_argentina())
    if datos is None:
        return _render_form(request, activa, sim, valores, errores,
                            error_general="Revisá los datos marcados.", status=422)
    try:
        nueva = crear_solicitud(
            db, activa.usuario, datos, sim, tarifa,
            Evidencia(ip=ip_cliente(request), user_agent=request.headers.get("user-agent", "")),
        )
    except SolicitudRechazada as exc:
        return _render_form(request, activa, sim, valores, error_general=str(exc), status=409)
    # Avisos a Luna en segundo plano (solo el ID o la cantidad, nunca datos personales).
    avisos.add_task(aviso_solicitud_nueva, nueva.id)
    if (hoy := solicitudes_de_hoy(db)) == config(db, "limite_diario_solicitudes"):
        avisos.add_task(aviso_limite_diario, hoy)
    return RedirectResponse("/mis-solicitudes?aviso=enviada", status_code=303)


@router.get("/mis-solicitudes", response_class=HTMLResponse)
def mis_solicitudes(
    request: Request,
    aviso: str = "",
    activa: SesionActiva | None = Depends(sesion_opcional),
    db: Session = Depends(get_db),
):
    if activa is None:
        return _al_login(request)
    return templates.TemplateResponse(
        request,
        "mis_solicitudes.html",
        {
            **contexto_sesion(activa),
            "solicitudes": solicitudes_del_usuario(db, activa.usuario),
            "aviso": aviso if aviso in {"enviada", "en_curso", "habilitada", "ya_habilitada"} else None,
            "habilitado": esta_habilitado(activa.usuario),
        },
    )


@router.get("/mis-solicitudes/{solicitud_id}", response_class=HTMLResponse)
def detalle(
    request: Request,
    solicitud_id: str,
    activa: SesionActiva | None = Depends(sesion_opcional),
    db: Session = Depends(get_db),
):
    if activa is None:
        return _al_login(request)
    solicitud = solicitud_del_usuario(db, activa.usuario, solicitud_id[:40])
    if solicitud is None:
        raise HTTPException(status_code=404, detail="No encontramos esa solicitud.")
    return templates.TemplateResponse(
        request, "solicitud_detalle.html", {**contexto_sesion(activa), "s": solicitud, "marcas": MARCAS_TARJETA}
    )

