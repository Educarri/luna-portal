"""Registro de intentos rechazados (F5). Sin datos en claro: índices ciegos, IP cifrada y referencias."""
import uuid

from sqlalchemy.orm import Session

from app.models.intento import IntentoRechazado
from app.models.usuario import Usuario
from app.services.sesiones import ahora


def registrar_intento(
    db: Session,
    usuario: Usuario,
    motivo: str,
    ip: str,
    *,
    cuil_hmac: str | None = None,
    cbu_hmac: str | None = None,
    solicitud_existente_id: uuid.UUID | None = None,
    invitacion_id: uuid.UUID | None = None,
    commit: bool = True,
) -> IntentoRechazado:
    intento = IntentoRechazado(
        creado_en=ahora(), usuario_id=usuario.id, motivo=motivo, ip=ip, cuil_hmac=cuil_hmac, cbu_hmac=cbu_hmac,
        solicitud_existente_id=solicitud_existente_id, invitacion_id=invitacion_id,
    )
    db.add(intento)
    if commit:
        db.commit()
    return intento
