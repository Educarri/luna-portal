"""
Alta y consulta de solicitudes.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.cifrado import indice_ciego
from app.core.config import TERMINOS_VERSION, ZONA_HORARIA
from app.models.solicitud import ESTADOS_ACTIVOS, Solicitud
from app.models.tarifa import TarjetaTarifa
from app.models.invitacion import Invitacion
from app.models.usuario import Usuario
from app.services.sesiones import ahora
from app.services.simulador import Simulacion, formatear_pesos
from app.services.tarifas import hoy_argentina
from app.services.configuracion import valor as config
from app.services.intentos import registrar_intento
from app.services.invitaciones import invitacion_de
from app.services.revision import calcular_integridad
from app.services.validaciones import DatosSolicitud, limpiar_user_agent, nombres_coinciden


class SolicitudRechazada(ValueError):
    """La solicitud no se puede crear. El mensaje se muestra al cliente."""


MENSAJE_EN_CURSO = "Ya tenés una solicitud en curso. Podés ver su estado en «Mis solicitudes»."
# F4: el mismo texto para todo rechazo cuyo motivo no se le puede decir al cliente (hoy: el DNI/CUIL ya tiene
# una solicitud activa de otra cuenta). No revela nada sobre un DNI. Luna recibe la alerta y llama a la titular.
MENSAJE_GENERICO = "No pudimos tomar tu solicitud por la web. Si tenés dudas, consultalo directamente con Luna."


@dataclass(frozen=True)
class Evidencia:
    ip: str
    user_agent: str


def solicitud_activa_del_usuario(db: Session, usuario: Usuario) -> Solicitud | None:
    return db.scalars(
        select(Solicitud).where(Solicitud.usuario_id == usuario.id, Solicitud.estado.in_(ESTADOS_ACTIVOS))
    ).first()


def solicitud_activa_misma_persona(db: Session, dni_h: str, cuil_h: str) -> Solicitud | None:
    """Una solicitud activa con el mismo DNI canónico o el mismo CUIL (de cualquier cuenta)."""
    return db.scalars(
        select(Solicitud)
        .where(or_(Solicitud.dni_hmac == dni_h, Solicitud.cuil_hmac == cuil_h), Solicitud.estado.in_(ESTADOS_ACTIVOS))
        .limit(1)
    ).first()


def solicitudes_de_hoy(db: Session) -> int:
    """Solicitudes creadas hoy (día de Argentina)."""
    inicio = datetime.combine(hoy_argentina(), time.min, tzinfo=ZONA_HORARIA)
    return db.scalar(select(func.count()).select_from(Solicitud).where(Solicitud.creada_en >= inicio)) or 0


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
        raise SolicitudRechazada(MENSAJE_EN_CURSO)

    dni_h = indice_ciego("dni", datos.dni)  # datos.dni ya viene derivado del CUIL (forma canónica)
    cuil_h = indice_ciego("cuil", datos.cuil)
    cbu_h = indice_ciego("cbu", datos.cbu)
    tel_h = indice_ciego("telefono", datos.telefono)

    hmacs = {"dni_hmac": dni_h, "cuil_hmac": cuil_h, "cbu_hmac": cbu_h, "telefono_hmac": tel_h}
    existente = solicitud_activa_misma_persona(db, dni_h, cuil_h)

    # El tope va ANTES que el chequeo del DNI: si no, pedir más que el tope con un CUIL ajeno servía para saber
    # si ese DNI tiene una solicitud activa (mensaje de tope vs. genérico) sin crear nada. El tope es de la
    # cuenta (lo fija Luna), no del DNI. Si además había una activa, el intento la referencia igual.
    if usuario.tope_efectivo is None or sim.efectivo > usuario.tope_efectivo:
        registrar_intento(db, usuario, "supera_tope", evidencia.ip, efectivo=sim.efectivo,
                          solicitud_existente_id=existente.id if existente else None, **hmacs)
        raise SolicitudRechazada(mensaje_tope(usuario.tope_efectivo or 0))

    # Reglas de /admin/configuracion. Van después del tope (que no depende del DNI) y responden con el mismo
    # mensaje genérico que F4: no se le dice al cliente cuál fue el motivo.
    espera = config(db, "espera_tras_rechazo_dias")
    referencia = {"solicitud_existente_id": existente.id if existente else None}
    desde = ahora() - timedelta(days=espera)
    if espera and db.scalars(select(Solicitud.id).where(
            Solicitud.estado == "rechazada",
            or_(Solicitud.cerrada_en >= desde, and_(Solicitud.cerrada_en.is_(None), Solicitud.actualizada_en >= desde)),
            or_(Solicitud.dni_hmac == dni_h, Solicitud.usuario_id == usuario.id)).limit(1)).first() is not None:
        registrar_intento(db, usuario, "espera_tras_rechazo", evidencia.ip, efectivo=sim.efectivo, **referencia, **hmacs)
        raise SolicitudRechazada(MENSAJE_GENERICO)
    if solicitudes_de_hoy(db) >= config(db, "limite_diario_solicitudes"):
        registrar_intento(db, usuario, "limite_diario", evidencia.ip, efectivo=sim.efectivo, **referencia, **hmacs)
        raise SolicitudRechazada(MENSAJE_GENERICO)

    if existente is not None:
        # F4/F5: respuesta genérica; el intento queda registrado sobre la solicitud existente (alerta en /admin).
        registrar_intento(db, usuario, "cuil_con_solicitud_activa", evidencia.ip, efectivo=sim.efectivo,
                          solicitud_existente_id=existente.id, **hmacs)
        raise SolicitudRechazada(MENSAJE_GENERICO)

    momento = ahora()
    solicitud = Solicitud(
        id=uuid.uuid4(),  # hace falta antes del INSERT: entra en el MAC de integridad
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
        tope_al_enviar=usuario.tope_efectivo,
        declaracion_titular=True,
        terminos_version=TERMINOS_VERSION,
        terminos_aceptados_en=momento,
        ip_origen=evidencia.ip,
        user_agent=limpiar_user_agent(evidencia.user_agent),
        alertas=calcular_alertas(db, usuario, datos, invitacion_de(db, usuario), dni_h, cuil_h, cbu_h, tel_h),
    )
    solicitud.integridad_mac = calcular_integridad(solicitud)
    db.add(solicitud)
    try:
        db.commit()
    except IntegrityError as exc:
        # Dos envíos simultáneos: los índices únicos parciales frenan el segundo. Se vuelve a mirar quién ganó
        # para responder lo mismo que si no hubiera habido carrera.
        db.rollback()
        if solicitud_activa_del_usuario(db, usuario) is not None:
            raise SolicitudRechazada(MENSAJE_EN_CURSO) from exc
        existente = solicitud_activa_misma_persona(db, dni_h, cuil_h)
        registrar_intento(db, usuario, "cuil_con_solicitud_activa", evidencia.ip, efectivo=sim.efectivo,
                          solicitud_existente_id=existente.id if existente else None, **hmacs)
        raise SolicitudRechazada(MENSAJE_GENERICO) from exc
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
