"""
Usuarios (clientes que entran con Google) y sus sesiones.

- El usuario se identifica por `google_sub` (estable), nunca por email.
- Se guarda lo mínimo: sub, email y nombre que entrega Google, más el tope de la cuenta (piloto por invitación).
- La sesión vive en el servidor. La cookie lleva un token aleatorio y en la base se guarda solo su SHA-256,
  así una copia de la base no permite secuestrar sesiones.
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Numeric, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.cifrado import TextoCifrado
from app.db.session import Base


class Usuario(Base):
    __tablename__ = "usuario"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    google_sub: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    nombre: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    ultimo_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Tope de efectivo de la cuenta (piloto): se copia de la invitación al usarla y Luna lo edita en /admin.
    # None = cuenta sin invitación: puede mirar, pero no pedir.
    tope_efectivo: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # Luna puede deshabilitar una cuenta ya habilitada (link reenviado o robado, cuenta equivocada).
    deshabilitada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    nota_deshabilitacion: Mapped[str | None] = mapped_column(TextoCifrado)

    sesiones: Mapped[list["Sesion"]] = relationship(back_populates="usuario")


class Sesion(Base):
    __tablename__ = "sesion"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usuario.id", ondelete="CASCADE"), nullable=False, index=True)
    creada_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ultimo_uso: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expira_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revocada: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Sesión de /admin: más corta y creada solo por /admin/login (allowlist; auth_time solo si Google lo manda).
    es_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    auth_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    usuario: Mapped[Usuario] = relationship(back_populates="sesiones")
