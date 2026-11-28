"""
Alta y consulta de solicitudes.
"""
import uuid
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.cifrado import indice_ciego
from app.core.config import TERMINOS_VERSION
from app.models.solicitud import ESTADOS_ACTIVOS, Solicitud
from app.models.tarifa import TarjetaTarifa
from app.models.invitacion import Invitacion
from app.models.usuario import Usuario
from app.services.sesiones import ahora
from app.services.simulador import Simulacion, formatear_pesos
from app.services.intentos import registrar_intento
from app.services.invitaciones import invitacion_de
from app.services.validaciones import DatosSolicitud, limpiar_user_agent, nombres_coinciden


class SolicitudRechazada(ValueError):
    """La solicitud no se puede crear. El mensaje se muestra al cliente."""


@dataclass(frozen=True)
class Evidencia:
    ip: str
    user_agent: str


def solicitud_activa_del_usuario(db: Session, usuario: Usuario) -> Solicitud | None:
    return db.scalars(
        select(Solicitud).where(Solicitud.usuario_id == usuario.id, Solicitud.estado.in_(ESTADOS_ACTIVOS))
    ).first()


def mensaje_tope(tope) -> str:
    return f"Tu monto máximo es ${formatear_pesos(tope)}. Volvé a simular con un monto menor."


def calcular_alertas(db: Session, usuario: Usuario, datos: DatosSolicitud, invitacion: Invitacion | None,
                     dni_h: str, cuil_h: str, cbu_h: str, tel_h: str) -> list[dict]:
    """
    Coincidencias con otras solicitudes (cualquier estado) y con la invitación. No rechazan: se muestran a Luna en /admin.
    """
    alertas: list[dict] = []
    vistos: set[tuple[str, uuid.UUID | None]] = set()

    def agregar(tipo: str, detalle: str, otra: Solicitud | None) -> None:
        clave = (tipo, otra.id if otra else None)
        if clave not in vistos:
            vistos.add(clave)
            alertas.append({"tipo": tipo, "detalle": detalle, "solicitud_relacionada": str(otra.id) if otra else None})

    if invitacion is not None and not nombres_coinciden(datos.nombre, datos.apellido, invitacion.nombre, invitacion.apellido):
        agregar("nombre_distinto_invitacion", "El nombre no coincide con el de la invitación", None)
    for otra in db.scalars(select(Solicitud).where(Solicitud.usuario_id == usuario.id, Solicitud.cuil_hmac != cuil_h)):
        agregar("cuil_distinto_misma_cuenta", "La misma cuenta ya presentó otro CUIL", otra)

    for otra in db.scalars(select(Solicitud).where(Solicitud.dni_hmac == dni_h, Solicitud.usuario_id != usuario.id)):
        agregar("dni_otra_cuenta", "El mismo DNI se usó desde otra cuenta de Google", otra)
    for otra in db.scalars(select(Solicitud).where(Solicitud.cbu_hmac == cbu_h, Solicitud.dni_hmac != dni_h)):
        agregar("cbu_otro_dni", "El mismo CBU/CVU se usó con otro DNI", otra)
    for otra in db.scalars(select(Solicitud).where(Solicitud.telefono_hmac == tel_h, Solicitud.dni_hmac != dni_h)):
        agregar("telefono_otro_dni", "El mismo teléfono se usó con otro DNI", otra)
    return alertas


def crear_solicitud(
    db: Session,
    usuario: Usuario,
    datos: DatosSolicitud,
    sim: Simulacion,
    tarifa: TarjetaTarifa,
    evidencia: Evidencia,
) -> Solicitud:
    if solicitud_activa_del_usuario(db, usuario) is not None:
        raise SolicitudRechazada("Ya tenés una solicitud en curso. Podés ver su estado en «Mis solicitudes».")

    dni_h = indice_ciego("dni", datos.dni)  # datos.dni ya viene derivado del CUIL (forma canónica)
    cuil_h = indice_ciego("cuil", datos.cuil)
    cbu_h = indice_ciego("cbu", datos.cbu)
    tel_h = indice_ciego("telefono", datos.telefono)

    activa_mismo_dni = db.scalars(
        select(Solicitud.id)
        .where(or_(Solicitud.dni_hmac == dni_h, Solicitud.cuil_hmac == cuil_h), Solicitud.estado.in_(ESTADOS_ACTIVOS))
        .limit(1)
    ).first()
    if activa_mismo_dni is not None:
        raise SolicitudRechazada("Ya hay una solicitud en curso con ese DNI. Si no la hiciste vos, contactá a Luna.")

    # Tope de la cuenta (lo fija Luna en la invitación), no del DNI: el DNI de un buen cliente no lo levanta.
    if usuario.tope_efectivo is None or sim.efectivo > usuario.tope_efectivo:
        registrar_intento(db, usuario, "supera_tope", evidencia.ip, cuil_hmac=cuil_h, cbu_hmac=cbu_h)
        raise SolicitudRechazada(mensaje_tope(usuario.tope_efectivo or 0))

    momento = ahora()
    solicitud = Solicitud(
        usuario_id=usuario.id,
        estado="enviada",
        creada_en=momento,
        actualizada_en=momento,
        modalidad="tarjeta_mp",
        efectivo=sim.efectivo,
        cuotas=sim.cuotas,
        total_tarjeta=sim.total,
        comision_mp=sim.comision_mp_tasa,
        margen=sim.margen_tasa,
        tarifa_vigente_desde=tarifa.vigente_desde,
        nombre=datos.nombre,
        apellido=datos.apellido,
        dni=datos.dni,
        cuil=datos.cuil,
        fecha_nacimiento=datos.fecha_nacimiento.isoformat(),
        telefono=datos.telefono,
        localidad=datos.localidad,
        cbu=datos.cbu,
        dni_hmac=dni_h,
        cuil_hmac=cuil_h,
        cbu_hmac=cbu_h,
        telefono_hmac=tel_h,
        tarjeta_marca=datos.tarjeta_marca,
        tarjeta_ultimos4=datos.tarjeta_ultimos4,
        declaracion_titular=True,
        terminos_version=TERMINOS_VERSION,
        terminos_aceptados_en=momento,
        ip_origen=evidencia.ip,
        user_agent=limpiar_user_agent(evidencia.user_agent),
        alertas=calcular_alertas(db, usuario, datos, invitacion_de(db, usuario), dni_h, cuil_h, cbu_h, tel_h),
    )
    db.add(solicitud)
    try:
        db.commit()
    except IntegrityError as exc:
        # Dos envíos simultáneos: los índices únicos parciales frenan el segundo.
        db.rollback()
        raise SolicitudRechazada("Ya tenés una solicitud en curso. Podés ver su estado en «Mis solicitudes».") from exc
    return solicitud


def solicitudes_del_usuario(db: Session, usuario: Usuario) -> list[Solicitud]:
    return list(db.scalars(
        select(Solicitud).where(Solicitud.usuario_id == usuario.id).order_by(Solicitud.creada_en.desc())
    ))


def solicitud_del_usuario(db: Session, usuario: Usuario, solicitud_id: str) -> Solicitud | None:
    """Siempre filtrada por el usuario de la sesión: una solicitud ajena da None (→ 404)."""
    try:
        sid = uuid.UUID(solicitud_id)
    except ValueError:
        return None
    return db.scalars(select(Solicitud).where(Solicitud.id == sid, Solicitud.usuario_id == usuario.id)).first()
