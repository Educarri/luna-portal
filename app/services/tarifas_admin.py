"""
Carga de tarifas desde /admin/configuracion. Nunca se edita una fila: se inserta una nueva con `vigente_desde`
de hoy en adelante y queda el historial (la solicitud guarda la tarifa con la que se simuló).
"""
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import CUOTAS_PERMITIDAS, IVA
from app.models.tarifa import TarjetaTarifa
from app.models.usuario import Usuario
from app.services.auditoria import auditar
from app.services.tarifas import hoy_argentina, tarifa_vigente

_RE_PORCENTAJE = re.compile(r"[0-9]{1,2}([.,][0-9]{1,2})?")
COMISION_MAXIMA = Decimal("0.2000")
MARGEN_MAXIMO = Decimal("0.5000")
NETO_MINIMO = Decimal("0.30")  # lo que le queda a Luna para entregar: al menos 30 % del total cobrado


class TarifaInvalida(ValueError):
    def __init__(self, errores: dict[str, str]):
        super().__init__("Revisá los datos de la tarifa.")
        self.errores = errores


def _porcentaje(texto: str) -> Decimal | None:
    texto = (texto or "").strip().replace("%", "").strip()
    if not _RE_PORCENTAJE.fullmatch(texto):
        return None
    return (Decimal(texto.replace(",", ".")) / 100).quantize(Decimal("0.0001"))


@dataclass(frozen=True)
class FilaTarifa:
    cuotas: int
    vigente: TarjetaTarifa | None
    programadas: list[TarjetaTarifa]


def resumen(db: Session) -> list[FilaTarifa]:
    hoy = hoy_argentina()
    filas = []
    for cuotas in CUOTAS_PERMITIDAS:
        futuras = list(db.scalars(select(TarjetaTarifa).where(
            TarjetaTarifa.cuotas == cuotas, TarjetaTarifa.vigente_desde > hoy).order_by(TarjetaTarifa.vigente_desde)))
        filas.append(FilaTarifa(cuotas, tarifa_vigente(db, cuotas, hoy), futuras))
    return filas


def cargar(db: Session, admin: Usuario, form: dict[str, str]) -> TarjetaTarifa:
    errores: dict[str, str] = {}
    texto_cuotas = (form.get("cuotas") or "").strip()
    cuotas = int(texto_cuotas) if texto_cuotas.isascii() and texto_cuotas.isdigit() else 0
    if cuotas not in CUOTAS_PERMITIDAS:
        errores["cuotas"] = "Elegí una cantidad de cuotas."
    comision = _porcentaje(form.get("comision", ""))
    if comision is None or not 0 <= comision <= COMISION_MAXIMA:
        errores["comision"] = "Comisión de Mercado Pago sin IVA, en %, por ejemplo 4,40."
    margen = _porcentaje(form.get("margen", ""))
    if margen is None or not 0 <= margen <= MARGEN_MAXIMO:
        errores["margen"] = "Margen de Luna en %, por ejemplo 15."
    try:
        desde = date.fromisoformat((form.get("vigente_desde") or "").strip())
        if desde < hoy_argentina():
            errores["vigente_desde"] = "La vigencia empieza hoy o más adelante (las anteriores no se tocan)."
    except ValueError:
        errores["vigente_desde"] = "Indicá desde qué día rige."
        desde = None
    if comision is not None and margen is not None and "comision" not in errores and "margen" not in errores:
        if 1 - comision * (1 + IVA) - margen < NETO_MINIMO:
            errores["margen"] = "Con esa comisión y ese margen el total del QR sería desproporcionado. Revisalos."
    if errores:
        raise TarifaInvalida(errores)
    tarifa = TarjetaTarifa(cuotas=cuotas, comision_mp=comision, margen=margen, vigente_desde=desde)
    db.add(tarifa)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise TarifaInvalida({"vigente_desde": "Ya hay una tarifa para esas cuotas desde ese día."}) from None
    auditar(db, admin, "tarifa_cargada", "tarifa", tarifa.id, cuotas=cuotas, comision_mp=str(comision),
            margen=str(margen), vigente_desde=desde.isoformat())
    db.commit()
    return tarifa
