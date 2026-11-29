"""Checklist en modo "simple" (demo): solo los pasos antes de aprobar; los demás existen pero no se usan."""
import pytest
from sqlalchemy import select

from app.core import config
from app.models import ChecklistPaso
from app.services import checklist
from tests.test_checklist import accion, crear, hasta_aprobar, marcar


@pytest.fixture(autouse=True)
def modo_simple(monkeypatch):
    monkeypatch.setattr(config, "CHECKLIST_DESEMBOLSO", "simple")


@pytest.fixture
def solicitud(client, db, tarifas):
    return crear(client, db)


def test_solo_los_pasos_antes_de_aprobar(client, db, solicitud):
    assert [p.clave for p in checklist.pasos_activos()] == ["alertas", "bcra", "llamada"]
    pagina = client.get(f"/admin/solicitudes/{solicitud.id}").text
    assert "Checklist antes de aprobar" in pagina
    for oculto in ("Generé el QR", "ACREDITADO", "ID de pago de Mercado Pago"):
        assert oculto not in pagina
    assert len(checklist.PASOS) == 7  # los pasos 3 a 6 siguen definidos


def test_aprobar_y_finalizar_sin_los_pasos_de_cobro(client, db, solicitud):
    hasta_aprobar(client, db, solicitud)
    pagina = client.get(f"/admin/solicitudes/{solicitud.id}").text
    assert "el cobro y la transferencia se hacen por fuera del portal" in pagina
    r = accion(client, db, solicitud, "finalizar")
    assert r.status_code == 200 and "Solicitud finalizada" in r.text
    db.refresh(solicitud)
    assert solicitud.estado == "finalizada"
    assert {p.paso for p in db.scalars(select(ChecklistPaso))} == {"alertas", "bcra", "llamada"}


def test_los_pasos_ocultos_no_se_pueden_marcar(client, db, solicitud):
    hasta_aprobar(client, db, solicitud)
    assert marcar(client, db, solicitud, "qr").status_code == 422


def test_el_orden_y_las_alertas_siguen_valiendo(client, db, solicitud):
    assert marcar(client, db, solicitud, "llamada").status_code == 422
    assert accion(client, db, solicitud, "aprobar").status_code == 422


def test_ficha_en_modo_simple(client, db, solicitud):
    hasta_aprobar(client, db, solicitud)
    r = client.get(f"/admin/solicitudes/{solicitud.id}/ficha")
    assert r.status_code == 200 and "2850590940090418135201" in r.text and "Llamada confirmada" in r.text
    assert "ID de pago de MP" not in r.text and "Titular del CBU" not in r.text


def test_mensaje_al_aprobar_en_modo_simple(client, db, solicitud):
    for paso in ("alertas", "bcra", "llamada"):
        marcar(client, db, solicitud, paso)
    r = accion(client, db, solicitud, "aprobar")
    assert "Seguí por fuera como siempre" in r.text and "QR (paso 3)" not in r.text
