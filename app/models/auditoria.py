"""
Auditoría de las acciones de /admin (docs/requisitos-seguridad-portal.md): quién, cuándo, qué y sobre qué.

`detalle` nunca lleva datos personales: solo ids, montos, estados y nombres de campos.
"""
import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class Auditoria(Base):
    __tablename__ = "auditoria"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    # Nulo solo en eventos sin cuenta conocida (por ejemplo, un login rechazado al panel).
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("usuario.id", ondelete="RESTRICT"), index=True)
    accion: Mapped[str] = mapped_column(String(50), nullable=False)
    objeto_tipo: Mapped[str | None] = mapped_column(String(30))
    objeto_id: Mapped[str | None] = mapped_column(String(40))
    detalle: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
