"""
Invitaciones del piloto cerrado (docs/plan-piloto-portal.md, sección 1).

- El link lleva un token aleatorio de 256 bits; en la base se guarda solo su SHA-256.
- Un solo uso: al usarla queda atada a una cuenta (`usuario_id` único: una cuenta, una invitación).
- Vence a los 7 días (`vence_en`); "vencida" se calcula, no se guarda.
- El tope de monto es de la cuenta (`Usuario.tope_efectivo`): se copia de la invitación al usarla.
- Nombre esperado, "recomendado por" y nota van cifrados (son datos personales).
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.cifrado import TextoCifrado
from app.db.session import Base
from app.models.usuario import Usuario

ESTADOS_INVITACION = ("pendiente", "usada", "revocada")


class Invitacion(Base):
    __tablename__ = "invitacion"
    __table_args__ = (
        CheckConstraint("estado IN ('pendiente', 'usada', 'revocada')", name="ck_invitacion_estado"),
        CheckConstraint("tope > 0", name="ck_invitacion_tope"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    estado: Mapped[str] = mapped_column(String(12), nullable=False, default="pendiente")

    nombre: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    apellido: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    recomendado_por_texto: Mapped[str | None] = mapped_column(TextoCifrado)
    recomendado_por_usuario_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("usuario.id", ondelete="RESTRICT"), index=True)
    nota: Mapped[str | None] = mapped_column(TextoCifrado)
    tope: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    creada_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    creada_por_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False)
    vence_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    usuario_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("usuario.id", ondelete="RESTRICT"), unique=True)
    usada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    usuario: Mapped[Usuario | None] = relationship(foreign_keys=[usuario_id])
    recomendado_por_usuario: Mapped[Usuario | None] = relationship(foreign_keys=[recomendado_por_usuario_id])
