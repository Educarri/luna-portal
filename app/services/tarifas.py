from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import ZONA_HORARIA
from app.models.tarifa import TarjetaTarifa


def hoy_argentina() -> date:
    return datetime.now(ZONA_HORARIA).date()


def tarifa_vigente(db: Session, cuotas: int, fecha: date | None = None) -> TarjetaTarifa | None:
    """La tarifa con `vigente_desde` más reciente que no sea posterior a `fecha`."""
    fecha = fecha or hoy_argentina()
    return db.scalars(
        select(TarjetaTarifa)
        .where(TarjetaTarifa.cuotas == cuotas, TarjetaTarifa.vigente_desde <= fecha)
        .order_by(TarjetaTarifa.vigente_desde.desc())
        .limit(1)
    ).first()
