"""Registro de intentos rechazados (F5). Sin datos en claro: índices ciegos, IP cifrada y referencias."""
import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.cifrado import indice_ciego
from app.models.intento import IntentoRechazado
from app.models.usuario import Usuario
from app.services.sesiones import ahora


def registrar_intento(
    db: Session,
    usuario: Usuario,
    motivo: str,
    ip: str,
    *,
    dni_hmac: str | None = None,
    cuil_hmac: str | None = None,
    cbu_hmac: str | None = None,
    telefono_hmac: str | None = None,
    efectivo: Decimal | None = None,
    solicitud_existente_id: uuid.UUID | None = None,
    invitacion_id: uuid.UUID | None = None,
    commit: bool = True,
) -> IntentoRechazado:
    intento = IntentoRechazado(
        creado_en=ahora(), usuario_id=usuario.id, motivo=motivo, ip=ip, ip_hmac=indice_ciego("ip", ip),
        dni_hmac=dni_hmac, cuil_hmac=cuil_hmac, cbu_hmac=cbu_hmac, telefono_hmac=telefono_hmac, efectivo=efectivo,
        solicitud_existente_id=solicitud_existente_id, invitacion_id=invitacion_id,
    )
    db.add(intento)
    if commit:
        db.commit()
    return intento
