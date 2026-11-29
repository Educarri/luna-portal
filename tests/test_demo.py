"""El comando de datos de demo genera las alertas que se van a mostrar (y solo corre en desarrollo)."""
import pytest
from sqlalchemy import select

import app.demo as demo
from app.models import IntentoRechazado, Solicitud
from app.services.alertas import calcular
from app.services.revision import campos_sin_integridad
from app.services.validaciones import cbu_valido, cuil_valido


@pytest.fixture
def base(db, tarifas, monkeypatch):
    monkeypatch.setattr(demo, "SessionLocal", lambda: _SinCerrar(db))
    return db


class _SinCerrar:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *args):
        return False


def test_datos_ficticios_validos():
    for p in demo.PERSONAS:
        assert cuil_valido(demo.cuil_de(p.dni, p.prefijo)) and cbu_valido(p.cbu)


def test_carga_las_solicitudes_con_sus_alertas(base, capsys):
    assert demo.cargar() == 0
    solicitudes = {f"{s.nombre} {s.apellido}": s for s in base.scalars(select(Solicitud))}
    assert set(solicitudes) == {"María Gómez", "Carlos Díaz", "Jorge Ruiz", "Lucía Fernández", "Ana Torres"}
    tipos = {nombre: {a.tipo: a.severidad for a in calcular(base, s)} for nombre, s in solicitudes.items()}
    assert tipos["María Gómez"] == {}
    assert tipos["Jorge Ruiz"]["cbu_otro_dni"] == "ALTA" and tipos["Carlos Díaz"]["cbu_otro_dni"] == "ALTA"
    assert tipos["Lucía Fernández"] == {"nombre_distinto_invitacion": "INFO"}
    assert tipos["Ana Torres"]["intento_dni_con_solicitud_activa"] == "ALTA"
    assert solicitudes["Carlos Díaz"].estado == "rechazada"
    assert all(campos_sin_integridad(s) == [] for s in solicitudes.values())
    assert base.scalars(select(IntentoRechazado)).one().motivo == "cuil_con_solicitud_activa"
    assert "/invitacion/" in capsys.readouterr().out


def test_no_se_carga_dos_veces(base):
    demo.cargar()
    assert demo.cargar() == 1


def test_no_corre_en_produccion(monkeypatch):
    monkeypatch.setattr(demo, "ES_PROD", True)
    assert demo.cargar() == 2
