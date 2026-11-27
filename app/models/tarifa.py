"""
Tarifas de la modalidad "tarjeta vía Mercado Pago".

Una fila por cantidad de cuotas y fecha de vigencia. Nunca se edita una fila vigente:
para cambiar una tarifa se inserta una nueva con `vigente_desde` posterior (queda el historial).
"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, Integer, Numeric, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class TarjetaTarifa(Base):
    __tablename__ = "tarjeta_tarifa"
    __table_args__ = (
        UniqueConstraint("cuotas", "vigente_desde", name="uq_tarifa_cuotas_vigencia"),
        CheckConstraint("cuotas >= 1", name="ck_tarifa_cuotas"),
        CheckConstraint("comision_mp >= 0 AND comision_mp < 1", name="ck_tarifa_comision"),
        CheckConstraint("margen >= 0 AND margen < 1", name="ck_tarifa_margen"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cuotas: Mapped[int] = mapped_column(Integer, nullable=False)
    # Fracciones: 0.0440 = 4,40 %. `comision_mp` es SIN IVA.
    comision_mp: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    margen: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    vigente_desde: Mapped[date] = mapped_column(Date, nullable=False)
    creada_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
