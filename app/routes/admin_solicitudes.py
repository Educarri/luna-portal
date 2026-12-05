"""
/admin/solicitudes: lista, detalle (lectura auditada, verificación de integridad S6), rechazo y ficha
para pasar al backoffice a mano. Mismo acceso que el resto del panel (sesión de admin y allowlist).
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core.deps import sesion_opcional, verificar_csrf_admin
from app.core.templates import contexto_admin, templates
from app.db.session import get_db
from app.models.solicitud import ESTADOS, Solicitud
from app.routes.admin import admin_o_login
from app.services.alertas import ReconocimientoInvalido, calcular, entidad_cbu, pendientes, reconocer
from app.services.auditoria import auditar
from app.services import bandeja
from app.services import checklist as servicio_checklist
from app.services.invitaciones import invitacion_de
from app.services.revision import (
    AccionInvalida,
    campos_sin_integridad,
    cantidades_por_estado,
    iniciar_revision,
    listar,
    rechazar,
    registrar_lectura,
)
from app.services.sesiones import SesionActiva
from app.services.validaciones import MARCAS_TARJETA

router = APIRouter(prefix="/admin/solicitudes")


def _solicitud_o_404(db: Session, solicitud_id: str) -> Solicitud:
    try:
        sid = uuid.UUID(solicitud_id[:40])
    except ValueError:
        raise HTTPException(status_code=404, detail="No encontramos esa solicitud.") from None
    s = db.get(Solicitud, sid)
    if s is None:
        raise HTTPException(status_code=404, detail="No encontramos esa solicitud.")
    return s


def _integridad_o_409(request: Request, db: Session, activa: SesionActiva, s: Solicitud):
    """S6: si los datos no coinciden con sus índices ciegos, no se muestran y se falla cerrado."""
    malos = campos_sin_integridad(s)
    if not malos:
        return None
    auditar(db, activa.usuario, "integridad_fallida", "solicitud", s.id, campos=malos)
    db.commit()
    return templates.TemplateResponse(
        request, "admin/integridad_fallida.html", {**contexto_admin(activa, db, "solicitudes"), "s": s}, status_code=409)


def render_detalle(request: Request, db: Session, activa: SesionActiva, s: Solicitud, mensaje: str | None = None,
                   error: str | None = None, status: int = 200, vista: str = "detalle"):
    """Toda pantalla con los datos completos pasa por acá: verifica la integridad (S6) y audita la lectura."""
    if (falla := _integridad_o_409(request, db, activa, s)) is not None:
        return falla
    alertas = calcular(db, s)
    registrar_lectura(db, activa.usuario, s, vista=vista,
                      relacionadas=sorted({a.relacionada_id for a in alertas if a.nombres and a.relacionada_id}))
    return templates.TemplateResponse(
        request,
        "admin/solicitud.html",
        {
            **contexto_admin(activa, db, "solicitudes"),
            "s": s,
            "proximo": bandeja.proximo_paso(db, s, pendientes(alertas)),
            "alertas": alertas,
            "pendientes": pendientes(alertas),
            "checklist": servicio_checklist.estado(db, s),
            "espera": servicio_checklist.espera_hasta(db, s),
            "exige_fondos": servicio_checklist.exige_fondos_liberados(db, s),
            "falta_fondos": servicio_checklist.falta_confirmar_fondos(db, s),
            "checklist_completo": servicio_checklist.checklist_completo(),
            "entidad": entidad_cbu(s.cbu),
            "invitacion": invitacion_de(db, s.usuario),
            "marcas": MARCAS_TARJETA,
            "mensaje": mensaje,
            "error": error,
        },
        status_code=status,
    )


@router.get("", response_class=HTMLResponse)
def lista(request: Request, estado: str = "activas", activa: SesionActiva | None = Depends(sesion_opcional),
          db: Session = Depends(get_db)):
    if (ir := admin_o_login(activa)) is not None:
        return ir
    estado = estado if estado in ESTADOS or estado in ("activas", "todas") else "activas"
    auditar(db, activa.usuario, "vista", vista="solicitudes", estado=estado)  # la lista muestra nombres
    db.commit()
    return templates.TemplateResponse(request, "admin/solicitudes.html", {
        **contexto_admin(activa, db, "solicitudes"),
        "filas": bandeja.filas(db, listar(db, None if estado == "todas" else estado)),
        "estado": estado,
        "estados": ESTADOS,
        "cantidades": cantidades_por_estado(db),
    })


@router.get("/{solicitud_id}", response_class=HTMLResponse)
def detalle(request: Request, solicitud_id: str, activa: SesionActiva | None = Depends(sesion_opcional),
            db: Session = Depends(get_db)):
    if (ir := admin_o_login(activa)) is not None:
        return ir
    s = _solicitud_o_404(db, solicitud_id)
    return render_detalle(request, db, activa, s)


@router.get("/{solicitud_id}/ficha", response_class=HTMLResponse)
def ficha(request: Request, solicitud_id: str, activa: SesionActiva | None = Depends(sesion_opcional),
          db: Session = Depends(get_db)):
    """Datos para cargar a mano en el backoffice (la API de integración está fuera del piloto)."""
    if (ir := admin_o_login(activa)) is not None:
        return ir
    s = _solicitud_o_404(db, solicitud_id)
    if s.estado not in ("aprobada", "finalizada"):
        raise HTTPException(status_code=409, detail="La ficha está disponible cuando la solicitud está aprobada.")
    if (falla := _integridad_o_409(request, db, activa, s)) is not None:
        return falla
    registrar_lectura(db, activa.usuario, s, vista="ficha")
    return templates.TemplateResponse(request, "admin/ficha.html", {
        **contexto_admin(activa, db, "solicitudes"), "s": s, "marcas": MARCAS_TARJETA, "invitacion": invitacion_de(db, s.usuario),
        "verificaciones": {i["paso"].clave: i for i in servicio_checklist.estado(db, s)}})


@router.post("/{solicitud_id}/rechazar", response_class=HTMLResponse)
async def rechazar_solicitud(request: Request, solicitud_id: str, activa: SesionActiva = Depends(verificar_csrf_admin),
                             db: Session = Depends(get_db)):
    s = _solicitud_o_404(db, solicitud_id)
    form = await request.form()
    try:
        # Se puede rechazar aunque los datos no pasen la integridad (es lo que corresponde); la pantalla de
        # después igual pasa por S6 y no muestra datos adulterados.
        rechazar(db, activa.usuario, s, str(form.get("nota", ""))[:1200])
    except AccionInvalida as exc:
        return render_detalle(request, db, activa, s, error=str(exc), status=422, vista="post")
    return render_detalle(request, db, activa, s, mensaje="Solicitud rechazada.", vista="post")


@router.post("/{solicitud_id}/alertas", response_class=HTMLResponse)
async def reconocer_alerta(request: Request, solicitud_id: str, activa: SesionActiva = Depends(verificar_csrf_admin),
                           db: Session = Depends(get_db)):
    s = _solicitud_o_404(db, solicitud_id)
    if (falla := _integridad_o_409(request, db, activa, s)) is not None:
        return falla
    iniciar_revision(db, activa.usuario, s)
    form = await request.form()
    try:
        alerta = reconocer(db, activa.usuario, s, str(form.get("clave", "")), str(form.get("nota", ""))[:600])
    except ReconocimientoInvalido as exc:
        return render_detalle(request, db, activa, s, error=str(exc), status=422, vista="post")
    return render_detalle(request, db, activa, s, mensaje=f"Alerta {alerta.severidad} reconocida.", vista="post")


@router.post("/{solicitud_id}/checklist/{paso}", response_class=HTMLResponse)
async def marcar_paso(request: Request, solicitud_id: str, paso: str,
                      activa: SesionActiva = Depends(verificar_csrf_admin), db: Session = Depends(get_db)):
    s = _solicitud_o_404(db, solicitud_id)
    if (falla := _integridad_o_409(request, db, activa, s)) is not None:
        return falla
    iniciar_revision(db, activa.usuario, s)
    form = await request.form()
    valores = {c: str(form.get(c, ""))[:600] for c in
               ("nota", "acreditado_en", "fondos_liberados", "coincide", "mp_pago_id", "comprobante")}
    try:
        marcado = servicio_checklist.marcar(db, activa.usuario, s, paso[:20], valores)
    except AccionInvalida as exc:
        return render_detalle(request, db, activa, s, error=str(exc), status=422, vista="post")
    return render_detalle(request, db, activa, s, mensaje=f"Paso {marcado.numero} marcado.", vista="post")


@router.post("/{solicitud_id}/aprobar", response_class=HTMLResponse)
def aprobar_solicitud(request: Request, solicitud_id: str, activa: SesionActiva = Depends(verificar_csrf_admin),
                      db: Session = Depends(get_db)):
    s = _solicitud_o_404(db, solicitud_id)
    if (falla := _integridad_o_409(request, db, activa, s)) is not None:
        return falla
    try:
        servicio_checklist.aprobar(db, activa.usuario, s)
    except AccionInvalida as exc:
        return render_detalle(request, db, activa, s, error=str(exc), status=422, vista="post")
    siguiente = ("Seguí con el QR (paso 3)." if servicio_checklist.checklist_completo()
                 else "Seguí por fuera como siempre y, al terminar, marcala como finalizada.")
    return render_detalle(request, db, activa, s, mensaje=f"Solicitud aprobada. {siguiente}", vista="post")


@router.post("/{solicitud_id}/finalizar", response_class=HTMLResponse)
def finalizar_solicitud(request: Request, solicitud_id: str, activa: SesionActiva = Depends(verificar_csrf_admin),
                        db: Session = Depends(get_db)):
    s = _solicitud_o_404(db, solicitud_id)
    if (falla := _integridad_o_409(request, db, activa, s)) is not None:
        return falla
    try:
        servicio_checklist.finalizar(db, activa.usuario, s)
    except AccionInvalida as exc:
        return render_detalle(request, db, activa, s, error=str(exc), status=422, vista="post")
    return render_detalle(request, db, activa, s, mensaje="Solicitud finalizada. ✦", vista="post")
