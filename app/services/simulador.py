"""
Simulador de la modalidad "tarjeta vía Mercado Pago".

El cliente quiere recibir `efectivo` en mano. Paga con su tarjeta un QR por `total`.
De ese total, MP se queda con su comisión + IVA y Luna con su margen (ambos sobre el total):

    total = ceil( efectivo / (1 − comision_mp × (1 + IVA) − margen) )

Las cuotas son "con interés": el interés lo cobra el emisor de la tarjeta al cliente, por fuera
de este cálculo. `cuota_referencia` es total / cuotas, sin esos intereses.

Todo con Decimal. Nunca float.
"""
import re
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

from app.core.config import CUOTAS_PERMITIDAS, IVA, SIM_MONTO_MAX, SIM_MONTO_MIN

PESO = Decimal("1")
CENTAVO = Decimal("0.01")


class SimulacionInvalida(ValueError):
    """Datos de entrada fuera de lo permitido. El mensaje se puede mostrar al cliente."""


@dataclass(frozen=True)
class Simulacion:
    efectivo: Decimal
    cuotas: int
    total: Decimal
    cuota_referencia: Decimal
    comision_mp_con_iva: Decimal
    margen_luna: Decimal
    comision_mp_tasa: Decimal
    margen_tasa: Decimal


def parsear_monto(texto: str) -> Decimal:
    """
    Acepta montos enteros en pesos como los escribe la gente: "100000", "100.000", "$ 100.000".
    Rechaza centavos, negativos y cualquier otra cosa.
    """
    limpio = (texto or "").strip().replace("$", "").replace(" ", "")
    if re.fullmatch(r"[0-9]{1,3}(\.[0-9]{3})+", limpio):
        limpio = limpio.replace(".", "")
    if not re.fullmatch(r"[0-9]{1,9}", limpio):
        raise SimulacionInvalida("Ingresá un monto en pesos, sin centavos (por ejemplo 100000).")
    try:
        return Decimal(limpio)
    except InvalidOperation as exc:  # pragma: no cover - el regex ya lo garantiza
        raise SimulacionInvalida("Monto inválido.") from exc


def simular(
    efectivo: Decimal,
    cuotas: int,
    comision_mp: Decimal,
    margen: Decimal,
    *,
    monto_min: Decimal = SIM_MONTO_MIN,
    monto_max: Decimal = SIM_MONTO_MAX,
) -> Simulacion:
    if not isinstance(efectivo, Decimal) or not isinstance(comision_mp, Decimal) or not isinstance(margen, Decimal):
        raise TypeError("efectivo, comision_mp y margen deben ser Decimal")
    if cuotas not in CUOTAS_PERMITIDAS:
        raise SimulacionInvalida(f"Elegí una cantidad de cuotas válida: {', '.join(map(str, CUOTAS_PERMITIDAS))}.")
    if efectivo != efectivo.to_integral_value():
        raise SimulacionInvalida("El monto tiene que ser en pesos enteros.")
    if efectivo < monto_min or efectivo > monto_max:
        raise SimulacionInvalida(
            f"El monto tiene que estar entre ${_formatear(monto_min)} y ${_formatear(monto_max)}."
        )

    comision_con_iva_tasa = comision_mp * (1 + IVA)
    neto = 1 - comision_con_iva_tasa - margen
    if neto <= 0:
        # Error de configuración de tarifas, no del cliente.
        raise ValueError("Tarifa inválida: comisión + margen ≥ 100 %")

    total = (efectivo / neto).quantize(PESO, rounding=ROUND_CEILING)
    comision = (total * comision_con_iva_tasa).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    # El margen es lo que queda: así efectivo + comisión + margen == total exacto
    # (el redondeo hacia arriba al peso queda a favor de Luna).
    margen_monto = total - efectivo - comision

    return Simulacion(
        efectivo=efectivo,
        cuotas=cuotas,
        total=total,
        cuota_referencia=(total / cuotas).quantize(CENTAVO, rounding=ROUND_HALF_UP),
        comision_mp_con_iva=comision,
        margen_luna=margen_monto,
        comision_mp_tasa=comision_mp,
        margen_tasa=margen,
    )


def _formatear(monto: Decimal) -> str:
    """Formato argentino: 1.234.567 (sin centavos) o 1.234,56."""
    if monto == monto.to_integral_value():
        return f"{int(monto):,}".replace(",", ".")
    entero, dec = f"{monto.quantize(CENTAVO):,.2f}".split(".")
    return f"{entero.replace(',', '.')},{dec}"


formatear_pesos = _formatear
