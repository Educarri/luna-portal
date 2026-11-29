"""
Tablas del panel de Luna: configuración editable, alertas reconocidas y pasos del checklist de desembolso.
Las notas y los datos de cada paso van cifrados; la auditoría lleva solo ids y nombres de pasos.
"""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.cifrado import TextoCifrado
from app.db.session import Base


class Configuracion(Base):
    """Valores que Luna edita en /admin/configuracion (los valores por defecto viven en el código)."""
    __tablename__ = "configuracion"

    clave: Mapped[str] = mapped_column(String(50), primary_key=True)
    valor: Mapped[str] = mapped_column(String(50), nullable=False)
    actualizada_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actualizada_por_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False)


class AlertaReconocida(Base):
    """Luna revisó esta alerta de esta solicitud. `clave` identifica la alerta (tipo + lo que la dispara)."""
    __tablename__ = "alerta_reconocida"
    __table_args__ = (UniqueConstraint("solicitud_id", "clave", name="uq_alerta_reconocida"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    solicitud_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("solicitud.id", ondelete="RESTRICT"), nullable=False,
                                                    index=True)
    clave: Mapped[str] = mapped_column(String(120), nullable=False)
    severidad: Mapped[str] = mapped_column(String(10), nullable=False)
    nota: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    reconocida_por_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False)
    reconocida_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ChecklistPaso(Base):
    """Un paso del checklist de desembolso marcado por Luna (orden forzado, ver app/services/checklist.py)."""
    __tablename__ = "checklist_paso"
    __table_args__ = (UniqueConstraint("solicitud_id", "paso", name="uq_checklist_paso"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    solicitud_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("solicitud.id", ondelete="RESTRICT"), nullable=False,
                                                    index=True)
    paso: Mapped[str] = mapped_column(String(20), nullable=False)
    marcado_por_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False)
    marcado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    nota: Mapped[str | None] = mapped_column(TextoCifrado)
    datos: Mapped[str | None] = mapped_column(TextoCifrado)  # JSON cifrado: ID de pago de MP, comprobante, etc.
    # Índice ciego del ID de pago de MP (paso 6): el mismo pago no puede justificar dos desembolsos.
    unico_hmac: Mapped[str | None] = mapped_column(String(64), unique=True)
