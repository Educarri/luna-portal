from datetime import date
from decimal import Decimal

import pytest

from app.models import TarjetaTarifa
from app.services.simulador import SimulacionInvalida, formatear_pesos, parsear_monto, simular
from app.services.tarifas import tarifa_vigente

C = Decimal("0.0440")
M = Decimal("0.1500")


class TestSimular:
    def test_caso_de_referencia_100000(self):
        """Mismo ejemplo que docs/contrato-integracion.md."""
        sim = simular(Decimal("100000"), 6, C, M)
        assert sim.total == Decimal("125509")
        assert sim.comision_mp_con_iva == Decimal("6682.10")
        assert sim.margen_luna == Decimal("18826.90")
        assert sim.cuota_referencia == Decimal("20918.17")

    @pytest.mark.parametrize("efectivo", ["10000", "33333", "100000", "250001", "999999", "1000000"])
    @pytest.mark.parametrize("cuotas", [1, 3, 6, 9, 12])
    def test_componentes_suman_el_total_exacto(self, efectivo, cuotas):
        sim = simular(Decimal(efectivo), cuotas, C, M)
        assert sim.efectivo + sim.comision_mp_con_iva + sim.margen_luna == sim.total

    @pytest.mark.parametrize("efectivo", ["10000", "77777", "100000", "1000000"])
    def test_luna_nunca_cobra_menos_que_su_margen(self, efectivo):
        sim = simular(Decimal(efectivo), 3, C, M)
        assert sim.margen_luna >= sim.total * M - Decimal("0.01")
        assert sim.total == sim.total.to_integral_value()

    def test_el_total_no_depende_de_las_cuotas_con_misma_tarifa(self):
        totales = {simular(Decimal("50000"), n, C, M).total for n in (1, 3, 6, 9, 12)}
        assert len(totales) == 1

    def test_sin_comision_ni_margen_total_igual_efectivo(self):
        sim = simular(Decimal("50000"), 1, Decimal("0"), Decimal("0"))
        assert sim.total == Decimal("50000")
        assert sim.margen_luna == Decimal("0")

    @pytest.mark.parametrize("efectivo", ["9999", "1000001", "0"])
    def test_fuera_de_limites(self, efectivo):
        with pytest.raises(SimulacionInvalida):
            simular(Decimal(efectivo), 6, C, M)

    @pytest.mark.parametrize("cuotas", [0, 2, 24, -1])
    def test_cuotas_invalidas(self, cuotas):
        with pytest.raises(SimulacionInvalida):
            simular(Decimal("100000"), cuotas, C, M)

    def test_centavos_rechazados(self):
        with pytest.raises(SimulacionInvalida):
            simular(Decimal("100000.50"), 6, C, M)

    def test_float_rechazado(self):
        with pytest.raises(TypeError):
            simular(100000.0, 6, C, M)  # type: ignore[arg-type]

    def test_tarifa_imposible(self):
        with pytest.raises(ValueError):
            simular(Decimal("100000"), 6, Decimal("0.5"), Decimal("0.5"))


class TestParsearMonto:
    @pytest.mark.parametrize("texto,esperado", [
        ("100000", "100000"), ("100.000", "100000"), ("$ 100.000", "100000"),
        ("$1.250.000", "1250000"), (" 50000 ", "50000"),
    ])
    def test_formatos_validos(self, texto, esperado):
        assert parsear_monto(texto) == Decimal(esperado)

    @pytest.mark.parametrize("texto", ["", "abc", "-100", "100,50", "1e5", "10.00", "100.0000", "1234567890"])
    def test_formatos_invalidos(self, texto):
        with pytest.raises(SimulacionInvalida):
            parsear_monto(texto)


def test_formatear_pesos():
    assert formatear_pesos(Decimal("125509")) == "125.509"
    assert formatear_pesos(Decimal("6682.10")) == "6.682,10"
    assert formatear_pesos(Decimal("0.5")) == "0,50"


class TestTarifaVigente:
    def test_toma_la_mas_reciente_no_futura(self, db):
        db.add_all([
            TarjetaTarifa(cuotas=6, comision_mp=Decimal("0.0440"), margen=Decimal("0.15"), vigente_desde=date(2026, 11, 26)),
            TarjetaTarifa(cuotas=6, comision_mp=Decimal("0.0500"), margen=Decimal("0.15"), vigente_desde=date(2026, 12, 15)),
        ])
        db.commit()
        assert tarifa_vigente(db, 6, date(2026, 12, 1)).comision_mp == Decimal("0.0440")
        assert tarifa_vigente(db, 6, date(2026, 12, 15)).comision_mp == Decimal("0.0500")
        assert tarifa_vigente(db, 6, date(2026, 11, 1)) is None
        assert tarifa_vigente(db, 3, date(2026, 12, 1)) is None
