"""Rediseño del panel /admin: bandeja (próximo paso, alertas, números), botón Aprobar, CSP en plantillas."""
import re
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core import config
from app.models.auditoria import Auditoria
from app.services import bandeja
from tests.test_checklist import accion, crear, hasta_aprobar, marcar

PLANTILLAS_ADMIN = Path(__file__).resolve().parent.parent / "app" / "templates" / "admin"


@pytest.fixture
def modo_completo(monkeypatch):
    monkeypatch.setattr(config, "CHECKLIST_DESEMBOLSO", "completo")


@pytest.fixture
def modo_simple(monkeypatch):
    monkeypatch.setattr(config, "CHECKLIST_DESEMBOLSO", "simple")


# ── Plantillas: CSP y autoescape ──────────────────────────────────────────
@pytest.mark.parametrize("plantilla", sorted(PLANTILLAS_ADMIN.glob("*.html")), ids=lambda p: p.name)
def test_plantillas_admin_sin_estilos_ni_scripts_en_linea(plantilla):
    texto = plantilla.read_text(encoding="utf-8")
    assert not re.search(r"\sstyle\s*=", texto, re.I), "atributo style= rompe la CSP"
    assert not re.search(r"<style", texto, re.I)
    assert not re.search(r"\son[a-z]+\s*=", texto, re.I), "handler en línea rompe la CSP"
    for m in re.finditer(r"<script\b[^>]*>", texto, re.I):
        assert "src=" in m.group(0), "script en línea rompe la CSP"
    assert "|safe" not in texto.replace(" ", "")
    assert "javascript:" not in texto.lower()


def test_formularios_post_del_admin_llevan_csrf():
    for plantilla in PLANTILLAS_ADMIN.glob("*.html"):
        texto = plantilla.read_text(encoding="utf-8")
        for form in re.findall(r"<form\b[^>]*method=\"post\".*?</form>", texto, re.S | re.I):
            assert 'name="csrf_token"' in form, f"{plantilla.name}: form POST sin CSRF"


# ── bandeja.proximo_paso por estado ───────────────────────────────────────
def test_proximo_paso_en_revision_sigue_el_orden(client, db, tarifas, modo_completo):
    s = crear(client, db)
    assert bandeja.proximo_paso(db, s) == "Revisar alertas"
    marcar(client, db, s, "alertas")
    assert bandeja.proximo_paso(db, s) == "Consultar BCRA o ARCA"
    marcar(client, db, s, "bcra")
    assert bandeja.proximo_paso(db, s) == "Llamar al cliente"
    marcar(client, db, s, "llamada")
    assert bandeja.proximo_paso(db, s) == "Aprobar o rechazar"


def test_proximo_paso_aprobada_modo_completo(client, db, tarifas, modo_completo):
    s = crear(client, db)
    hasta_aprobar(client, db, s)
    db.refresh(s)
    assert bandeja.proximo_paso(db, s) == "Generar el QR"


def test_proximo_paso_aprobada_modo_simple(client, db, tarifas, modo_simple):
    s = crear(client, db)
    hasta_aprobar(client, db, s)
    db.refresh(s)
    assert bandeja.proximo_paso(db, s) == "Transferir y finalizar"


def test_proximo_paso_vacio_en_estados_cerrados(client, db, tarifas, modo_simple):
    s = crear(client, db)
    hasta_aprobar(client, db, s)
    accion(client, db, s, "finalizar")
    db.refresh(s)
    assert s.estado == "finalizada"
    assert bandeja.proximo_paso(db, s) == ""
    assert bandeja.filas(db, [s])[0].alertas_pendientes == []


def test_resumen_alertas_chip():
    class A:
        def __init__(self, sev):
            self.severidad = sev

    f = bandeja.FilaBandeja(s=None, alertas_pendientes=[])
    assert f.resumen_alertas is None
    f.alertas_pendientes = [A("ALTA")]
    assert f.resumen_alertas == ("1 alta", "alta")
    f.alertas_pendientes = [A("ALTA"), A("ALTA"), A("MEDIA")]
    assert f.resumen_alertas == ("2 altas", "alta")
    f.alertas_pendientes = [A("MEDIA"), A("INFO")]
    assert f.resumen_alertas == ("2 alertas", "media")
    f.alertas_pendientes = [A("INFO")]
    assert f.resumen_alertas == ("1 alerta", "info")


# ── Inicio: números, bandeja y auditoría ──────────────────────────────────
def test_inicio_vacio_muestra_ceros_y_estado_vacio(client, db, tarifas):
    from tests.test_admin import loguear_admin
    loguear_admin(client)
    r = client.get("/admin")
    assert r.status_code == 200
    assert "nada pendiente" in r.text and "todo revisado" in r.text
    assert "No hay solicitudes" in r.text


def test_inicio_muestra_numeros_y_audita_la_vista(client, db, tarifas, modo_simple):
    s = crear(client, db, efectivo="100000")
    r = client.get("/admin")
    assert r.status_code == 200 and s.nombre in r.text and "Llamar" not in r.text
    assert "Revisar alertas" in r.text
    vistas = db.scalars(select(Auditoria).where(Auditoria.accion == "vista")).all()
    assert vistas and vistas[-1].detalle.get("vista") == "inicio"
    assert s.nombre not in str(vistas[-1].detalle) and s.cuil not in str(vistas[-1].detalle)
    res = bandeja.resumen(db, bandeja.filas(db, [s]))
    assert (res.para_revisar, res.por_finalizar, res.efectivo_por_finalizar) == (1, 0, Decimal(0))

    hasta_aprobar(client, db, s)
    db.refresh(s)
    r = client.get("/admin")
    assert "$100.000 a transferir" in r.text or "100.000" in r.text
    res = bandeja.resumen(db, bandeja.filas(db, [s]))
    assert res.para_revisar == 0 and res.por_finalizar == 1
    assert isinstance(res.efectivo_por_finalizar, Decimal) and res.efectivo_por_finalizar == Decimal("100000")
    assert "nada pendiente" in r.text


def test_inicio_exige_admin(client, db):
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code in (302, 303, 307, 401, 403)


# ── Botón Aprobar ─────────────────────────────────────────────────────────
def _boton_aprobar(html):
    m = re.search(r"<button[^>]*>\s*Aprobar solicitud[^<]*</button>", html)
    assert m, "no está el botón Aprobar"
    return m.group(0)


def test_aprobar_desactivado_con_pasos_pendientes(client, db, tarifas, modo_simple):
    s = crear(client, db)
    boton = _boton_aprobar(client.get(f"/admin/solicitudes/{s.id}").text)
    assert "disabled" in boton and "faltan 3" in boton
    marcar(client, db, s, "alertas")
    marcar(client, db, s, "bcra")
    assert "faltan 1" in _boton_aprobar(client.get(f"/admin/solicitudes/{s.id}").text)


def test_aprobar_activo_con_pasos_completos(client, db, tarifas, modo_simple):
    s = crear(client, db)
    for paso in ("alertas", "bcra", "llamada"):
        marcar(client, db, s, paso)
    boton = _boton_aprobar(client.get(f"/admin/solicitudes/{s.id}").text)
    assert "disabled" not in boton


def test_solo_el_paso_actual_tiene_formulario(client, db, tarifas, modo_simple):
    s = crear(client, db)
    html = client.get(f"/admin/solicitudes/{s.id}").text
    assert "/checklist/alertas" in html
    assert "/checklist/bcra" not in html and "/checklist/llamada" not in html


def test_link_rechazar_apunta_a_un_ancla_existente(client, db, tarifas, modo_simple):
    s = crear(client, db)
    html = client.get(f"/admin/solicitudes/{s.id}").text
    assert 'href="#rechazar"' in html and 'id="rechazar"' in html


def test_proximo_paso_con_alertas_nuevas_sin_revisar_pide_revisarlas(client, db, tarifas, modo_simple):
    """Si aparece una alerta después de marcar los pasos, aprobar y finalizar la rechazan: el próximo paso es revisarla."""
    from app.services.alertas import Alerta

    s = crear(client, db)
    hasta_aprobar(client, db, s)
    db.refresh(s)
    nueva = Alerta("x:1", "x", "ALTA", "Alerta de prueba")
    assert bandeja.proximo_paso(db, s, [nueva]) == "Revisar alertas"
    assert bandeja.proximo_paso(db, s, []) == "Transferir y finalizar"
