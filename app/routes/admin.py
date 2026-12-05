"""
Panel de Luna (/admin). Acceso solo con una sesión de admin:
- creada por /admin/login (OIDC con max_age y `sub` en ADMIN_SUBS; `auth_time` solo si Google lo manda),
- con duración corta (SESION_ADMIN_INACTIVIDAD / SESION_ADMIN_ABSOLUTA),
- y con el `sub` todavía en la allowlist en cada request.
Toda acción que cambia algo queda en `auditoria`.
"""
import uuid
from urllib.parse import parse_qs, quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import (
    ADMIN_AUTH_MAX_EDAD,
    BASE_URL,
    CUOTAS_PERMITIDAS,
    GOOGLE_REDIRECT_URI,
    SIM_MONTO_MAX,
    TOPE_CLIENTE_NUEVO,
)
from app.core.deps import es_sesion_admin, sesion_opcional, verificar_csrf_admin
from app.core.limites import limitar_por_ip
from app.core.templates import contexto_admin, templates
from app.db.session import get_db
from app.models.intento import MOTIVOS_INTENTO, IntentoRechazado
from app.models.invitacion import Invitacion
from app.models.usuario import Usuario
from app.routes.auth import oauth
from app.services.invitaciones import (
    InvitacionInvalida,
    arbol_recomendados,
    cadena_recomendaciones,
    clientes_habilitados,
    crear_invitacion,
    deshabilitar_cuenta,
    editar_tope,
    estado_vigente,
    recomendados_por,
    revocar_invitacion,
    validar_datos_invitacion,
)
from app.services import bandeja, configuracion, tarifas_admin
from app.services.revision import listar
from app.services.auditoria import auditar
from app.services.sesiones import SesionActiva
from app.services.tarifas import hoy_argentina
from app.services.simulador import formatear_pesos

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
    # max_age: Google vuelve a pedir la contraseña si el último login tiene más de 12 h (Google no devuelve auth_time).
    respuesta = await oauth.google.authorize_redirect(
        request, GOOGLE_REDIRECT_URI, prompt="select_account", max_age=int(ADMIN_AUTH_MAX_EDAD.total_seconds())
    )
    # El modo admin queda atado al `state` de ESTE flujo (el callback lo compara).
    request.session["admin_state"] = parse_qs(urlsplit(respuesta.headers["location"]).query).get("state", [""])[0]
    return respuesta


@router.get("", response_class=HTMLResponse)
def panel(request: Request, activa: SesionActiva | None = Depends(sesion_opcional), db: Session = Depends(get_db)):
    if (ir := admin_o_login(activa)) is not None:
        return ir
    activas = bandeja.filas(db, listar(db, "activas"))
    auditar(db, activa.usuario, "vista", vista="inicio")  # la bandeja muestra nombres
    db.commit()
    return templates.TemplateResponse(request, "admin/panel.html", {
        **contexto_admin(activa, db, "inicio"),
        "filas": activas,
        "resumen": bandeja.resumen(db, activas),
    })


# ── Invitaciones ──────────────────────────────────────────────────────────
CAMPOS_INVITACION = ("nombre", "apellido", "recomendado_por_texto", "recomendado_por_usuario_id", "tope", "nota")


def _texto_whatsapp(link: str) -> str:
    """Sin datos personales: solo el link y el aviso anti-estafas."""
    return (f"Hola! Te paso tu link personal para pedir tu adelanto con Luna Servicios: {link} "
            "Es de un solo uso y vence en 7 días. Luna nunca te pide pagos por adelantado.")


def _filas_invitaciones(db: Session) -> list[dict]:
    invitaciones = db.scalars(select(Invitacion).order_by(Invitacion.creada_en.desc()).limit(200)).all()
    reusos = dict(db.execute(
        select(IntentoRechazado.invitacion_id, func.count())
        .where(IntentoRechazado.motivo == "invitacion_reuso").group_by(IntentoRechazado.invitacion_id)
    ).all())
    return [{
        "inv": inv,
        "estado": estado_vigente(inv),
        "tope": (inv.usuario.tope_efectivo if inv.estado == "usada" and inv.usuario else inv.tope) or 0,
        "deshabilitada": bool(inv.usuario and inv.usuario.deshabilitada_en),
        "cadena": cadena_recomendaciones(db, inv),
        "recomendados": recomendados_por(db, inv.usuario_id) if inv.usuario_id else 0,
        "reusos": reusos.get(inv.id, 0),
    } for inv in invitaciones]


def _render_invitaciones(request, db, activa, valores=None, errores=None, creada=None, mensaje=None, status=200):
    auditar(db, activa.usuario, "vista", vista="invitaciones")  # nombres, emails y notas en pantalla
    db.commit()
    link = f"{BASE_URL}/invitacion/{creada[1]}" if creada else None
    return templates.TemplateResponse(
        request,
        "admin/invitaciones.html",
        {
            **contexto_admin(activa, db, "invitaciones"),
            "filas": _filas_invitaciones(db),
            "clientes": clientes_habilitados(db),
            "valores": valores or {"tope": str(int(TOPE_CLIENTE_NUEVO))},
            "errores": errores or {},
            "creada": creada[0] if creada else None,
            "link": link,
            "whatsapp": f"https://wa.me/?text={quote(_texto_whatsapp(link))}" if link else None,
            "mensaje": mensaje,
            "monto_max": SIM_MONTO_MAX,
        },
        status_code=status,
    )


@router.get("/invitaciones", response_class=HTMLResponse)
def invitaciones(request: Request, activa: SesionActiva | None = Depends(sesion_opcional), db: Session = Depends(get_db)):
    if (ir := admin_o_login(activa)) is not None:
        return ir
    return _render_invitaciones(request, db, activa)


@router.post("/invitaciones", response_class=HTMLResponse)
async def crear(request: Request, activa: SesionActiva = Depends(verificar_csrf_admin), db: Session = Depends(get_db)):
    form = await request.form()
    valores = {c: str(form.get(c, ""))[:600] for c in CAMPOS_INVITACION}
    try:
        datos = validar_datos_invitacion(db, valores)
    except InvitacionInvalida as exc:
        return _render_invitaciones(request, db, activa, valores, exc.errores, mensaje=str(exc), status=422)
    inv, token = crear_invitacion(db, activa.usuario, datos)
    # El link se muestra esta única vez: en la base queda solo el hash del token.
    return _render_invitaciones(request, db, activa, creada=(inv, token))


def _invitacion_o_404(db: Session, invitacion_id: str) -> Invitacion:
    try:
        iid = uuid.UUID(invitacion_id[:40])
    except ValueError:
        raise HTTPException(status_code=404, detail="No encontramos esa invitación.") from None
    inv = db.get(Invitacion, iid)
    if inv is None:
        raise HTTPException(status_code=404, detail="No encontramos esa invitación.")
    return inv


@router.post("/invitaciones/{invitacion_id}/revocar", response_class=HTMLResponse)
def revocar(request: Request, invitacion_id: str, activa: SesionActiva = Depends(verificar_csrf_admin),
            db: Session = Depends(get_db)):
    inv = _invitacion_o_404(db, invitacion_id)
    ok = revocar_invitacion(db, activa.usuario, inv)
    mensaje = "Invitación revocada." if ok else "Solo se puede revocar una invitación que todavía no se usó."
    return _render_invitaciones(request, db, activa, mensaje=mensaje, status=200 if ok else 409)


@router.post("/invitaciones/{invitacion_id}/tope", response_class=HTMLResponse)
async def cambiar_tope(request: Request, invitacion_id: str, activa: SesionActiva = Depends(verificar_csrf_admin),
                       db: Session = Depends(get_db)):
    inv = _invitacion_o_404(db, invitacion_id)
    form = await request.form()
    try:
        nuevo = editar_tope(db, activa.usuario, inv, str(form.get("tope", ""))[:20])
    except InvitacionInvalida as exc:
        return _render_invitaciones(request, db, activa, mensaje=exc.errores["tope"], status=422)
    return _render_invitaciones(request, db, activa, mensaje=f"Tope actualizado a ${formatear_pesos(nuevo)}.")


@router.post("/invitaciones/{invitacion_id}/deshabilitar", response_class=HTMLResponse)
async def deshabilitar(request: Request, invitacion_id: str, activa: SesionActiva = Depends(verificar_csrf_admin),
                       db: Session = Depends(get_db)):
    inv = _invitacion_o_404(db, invitacion_id)
    form = await request.form()
    try:
        deshabilitar_cuenta(db, activa.usuario, inv, str(form.get("nota", ""))[:600])
    except InvitacionInvalida as exc:
        return _render_invitaciones(request, db, activa, mensaje=exc.errores["nota"], status=422)
    return _render_invitaciones(request, db, activa,
                                mensaje="Cuenta deshabilitada. Para rehabilitarla, ponele un tope de nuevo.")


# ── Intentos rechazados y árbol de recomendados ───────────────────────────
@router.get("/intentos", response_class=HTMLResponse)
def intentos(request: Request, motivo: str = "", activa: SesionActiva | None = Depends(sesion_opcional),
             db: Session = Depends(get_db)):
    if (ir := admin_o_login(activa)) is not None:
        return ir
    consulta = select(IntentoRechazado).order_by(IntentoRechazado.creado_en.desc()).limit(300)
    if motivo in MOTIVOS_INTENTO:
        consulta = consulta.where(IntentoRechazado.motivo == motivo)
    filas = list(db.scalars(consulta))
    usuarios = {u.id: u for u in db.scalars(select(Usuario).where(Usuario.id.in_({f.usuario_id for f in filas})))}
    auditar(db, activa.usuario, "vista", vista="intentos", motivo=motivo or None)
    db.commit()
    return templates.TemplateResponse(request, "admin/intentos.html", {
        **contexto_admin(activa, db, "intentos"), "filas": filas, "usuarios": usuarios, "motivos": MOTIVOS_INTENTO,
        "motivo": motivo if motivo in MOTIVOS_INTENTO else ""})


@router.get("/recomendados/{usuario_id}", response_class=HTMLResponse)
def recomendados(request: Request, usuario_id: str, activa: SesionActiva | None = Depends(sesion_opcional),
                 db: Session = Depends(get_db)):
    if (ir := admin_o_login(activa)) is not None:
        return ir
    try:
        uid = uuid.UUID(usuario_id[:40])
    except ValueError:
        raise HTTPException(status_code=404, detail="No encontramos esa cuenta.") from None
    raiz = db.scalars(select(Invitacion).where(Invitacion.usuario_id == uid)).first()
    if raiz is None:
        raise HTTPException(status_code=404, detail="No encontramos esa cuenta.")
    auditar(db, activa.usuario, "vista", "usuario", uid, vista="recomendados")
    db.commit()
    return templates.TemplateResponse(request, "admin/recomendados.html", {
        **contexto_admin(activa, db, "invitaciones"), "raiz": raiz, "arbol": arbol_recomendados(db, uid)})


# ── Configuración: reglas y tarifas ───────────────────────────────────────
def _render_configuracion(request, db, activa, mensaje=None, errores=None, valores_form=None, errores_tarifa=None,
                          tarifa_form=None, status=200):
    return templates.TemplateResponse(request, "admin/configuracion.html", {
        **contexto_admin(activa, db, "configuracion"),
        "parametros": configuracion.PARAMETROS,
        "valores": configuracion.valores(db),
        "valores_form": valores_form or {},
        "errores": errores or errores_tarifa or {},
        "errores_tarifa": errores_tarifa or {},
        "tarifa_form": tarifa_form or {},
        "tarifas": tarifas_admin.resumen(db),
        "cuotas_permitidas": CUOTAS_PERMITIDAS,
        "hoy": hoy_argentina().isoformat(),
        "mensaje": mensaje,
    }, status_code=status)


@router.get("/configuracion", response_class=HTMLResponse)
def ver_configuracion(request: Request, activa: SesionActiva | None = Depends(sesion_opcional),
                      db: Session = Depends(get_db)):
    if (ir := admin_o_login(activa)) is not None:
        return ir
    return _render_configuracion(request, db, activa)


@router.post("/configuracion", response_class=HTMLResponse)
async def guardar_configuracion(request: Request, activa: SesionActiva = Depends(verificar_csrf_admin),
                                db: Session = Depends(get_db)):
    form = await request.form()
    valores_form = {c: str(form.get(c, ""))[:20] for c in configuracion.PARAMETROS}
    try:
        cambiadas = configuracion.guardar(db, activa.usuario, valores_form)
    except configuracion.ConfiguracionInvalida as exc:
        return _render_configuracion(request, db, activa, str(exc), exc.errores, valores_form, status=422)
    return _render_configuracion(request, db, activa, "Reglas guardadas." if cambiadas else "No había cambios.")


@router.post("/configuracion/tarifas", response_class=HTMLResponse)
async def cargar_tarifa(request: Request, activa: SesionActiva = Depends(verificar_csrf_admin),
                        db: Session = Depends(get_db)):
    form = await request.form()
    tarifa_form = {c: str(form.get(c, ""))[:20] for c in ("cuotas", "comision", "margen", "vigente_desde")}
    try:
        tarifa = tarifas_admin.cargar(db, activa.usuario, tarifa_form)
    except tarifas_admin.TarifaInvalida as exc:
        return _render_configuracion(request, db, activa, str(exc), errores_tarifa=exc.errores,
                                     tarifa_form=tarifa_form, status=422)
    return _render_configuracion(request, db, activa,
                                 f"Tarifa de {tarifa.cuotas} cuotas cargada desde el {tarifa.vigente_desde:%d/%m/%Y}.")
