"""
Intentos rechazados (docs/plan-piloto-portal.md, F5). Sin ningún dato en claro: solo índices ciegos,
la IP cifrada y referencias a la solicitud o invitación involucrada. /admin los muestra y calcula alertas con ellos.
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.cifrado import TextoCifrado
from app.db.session import Base

MOTIVOS_INTENTO = {
    "sin_invitacion": "Intentó pedir sin invitación",
    "invitacion_reuso": "Intentó usar un link de invitación que ya había usado otra cuenta",
    "cuil_con_solicitud_activa": "El DNI/CUIL ya tenía una solicitud activa de otra cuenta",
    "supera_tope": "Pidió más que el tope de su cuenta",
    "invitacion_no_valida": "Intentó usar un link de invitación vencido, revocado o inexistente",
    "invitacion_cuenta_ya_habilitada": "Una cuenta ya habilitada intentó usar otro link de invitación",
    "invitacion_cuenta_deshabilitada": "Una cuenta que Luna deshabilitó intentó usar otro link de invitación",
    "espera_tras_rechazo": "Volvió a pedir antes de que pasara la espera después de un rechazo",
    "limite_diario": "Se había alcanzado el límite diario de solicitudes nuevas",
}
_LISTA_MOTIVOS = ", ".join(f"'{m}'" for m in MOTIVOS_INTENTO)


class IntentoRechazado(Base):
    __tablename__ = "intento_rechazado"
    __table_args__ = (
        CheckConstraint(f"motivo IN ({_LISTA_MOTIVOS})", name="ck_intento_motivo"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False, index=True)
    motivo: Mapped[str] = mapped_column(String(40), nullable=False)
    # Índices ciegos para agrupar por persona, cuenta bancaria, teléfono o IP sin descifrar nada.
    dni_hmac: Mapped[str | None] = mapped_column(String(64), index=True)
    cuil_hmac: Mapped[str | None] = mapped_column(String(64), index=True)
    cbu_hmac: Mapped[str | None] = mapped_column(String(64), index=True)
    telefono_hmac: Mapped[str | None] = mapped_column(String(64), index=True)
    ip: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    ip_hmac: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    efectivo: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # monto pedido (no es dato personal)
    solicitud_existente_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("solicitud.id", ondelete="RESTRICT"), index=True)
    invitacion_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("invitacion.id", ondelete="RESTRICT"), index=True)
