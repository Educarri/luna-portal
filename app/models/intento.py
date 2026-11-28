"""
Intentos rechazados (docs/plan-piloto-portal.md, F5). Sin ningún dato en claro: solo índices ciegos,
la IP cifrada y referencias a la solicitud o invitación involucrada. /admin los muestra y calcula alertas con ellos.
"""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.cifrado import TextoCifrado
from app.db.session import Base

MOTIVOS_INTENTO = {
    "sin_invitacion": "Intentó pedir sin invitación",
    "invitacion_reuso": "Intentó usar un link de invitación que ya había usado otra cuenta",
    "cuil_con_solicitud_activa": "El DNI/CUIL ya tenía una solicitud activa de otra cuenta",
    "supera_tope": "Pidió más que el tope de su cuenta",
}


class IntentoRechazado(Base):
    __tablename__ = "intento_rechazado"
    __table_args__ = (
        CheckConstraint(
            "motivo IN ('sin_invitacion', 'invitacion_reuso', 'cuil_con_solicitud_activa', 'supera_tope')",
            name="ck_intento_motivo",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False, index=True)
    motivo: Mapped[str] = mapped_column(String(40), nullable=False)
    cuil_hmac: Mapped[str | None] = mapped_column(String(64), index=True)
    cbu_hmac: Mapped[str | None] = mapped_column(String(64), index=True)
    ip: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    solicitud_existente_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("solicitud.id", ondelete="RESTRICT"), index=True)
    invitacion_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("invitacion.id", ondelete="RESTRICT"), index=True)
