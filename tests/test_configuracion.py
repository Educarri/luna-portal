"""/admin/configuracion: reglas editables y tarifas; espera después de un rechazo y límite diario (paso 3d)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import Auditoria, IntentoRechazado, Solicitud, TarjetaTarifa
from app.services import configuracion
from app.services.solicitudes import MENSAJE_GENERICO
from app.services.tarifas import hoy_argentina, tarifa_vigente
from tests.ayudas import admin_de_prueba, habilitar, rechazar_hace
from tests.test_admin import csrf_actual, loguear_admin
from tests.test_auth import loguear
from tests.test_solicitudes import enviar

ORIGEN = {"origin": "http://testserver"}
OTRA_PERSONA = {"dni": "12345678", "cuil": "20123456786"}


def reglas(**cambios):
    return {**{c: str(p.defecto) for c, p in configuracion.PARAMETROS.items()}, **cambios}


def como(client, db, sub, **habilitacion):
    client.cookies.clear()
    loguear(client, sub=sub, email=f"{sub}@example.com")
    habilitar(db, client, **habilitacion)


# ── Página y reglas ───────────────────────────────────────────────────────
def test_configuracion_exige_admin(client, db):
    assert client.get("/admin/configuracion", follow_redirects=False).headers["location"] == "/admin/login"
    loguear(client)
    r = client.post("/admin/configuracion", headers=ORIGEN, data={**reglas(), "csrf_token": csrf_actual(db, client)})
    assert r.status_code == 403


def test_valores_por_defecto(client, db, tarifas):
    loguear_admin(client)
    r = client.get("/admin/configuracion")
    assert r.status_code == 200 and 'value="7"' in r.text and 'value="10"' in r.text and 'value="300000"' in r.text
    assert configuracion.valores(db) == {"espera_tras_rechazo_dias": 7, "limite_diario_solicitudes": 10,
                                         "umbral_monto_alto": 300000, "espera_monto_alto_horas": 24,
                                         "ventana_exposicion_dias": 180}


def test_guardar_reglas_queda_auditado(client, db, tarifas):
    loguear_admin(client)
    r = client.post("/admin/configuracion", headers=ORIGEN,
                    data={**reglas(limite_diario_solicitudes="25"), "csrf_token": csrf_actual(db, client)})
    assert r.status_code == 200 and "Reglas guardadas" in r.text
    assert configuracion.valor(db, "limite_diario_solicitudes") == 25
    registros = db.scalars(select(Auditoria).where(Auditoria.accion == "configuracion_editada")).all()
    assert [(a.objeto_id, a.detalle) for a in registros] == [("limite_diario_solicitudes", {"anterior": 10, "nuevo": 25})]


@pytest.mark.parametrize("clave,valor", [("limite_diario_solicitudes", "0"), ("espera_tras_rechazo_dias", "-1"),
                                          ("umbral_monto_alto", "abc"), ("espera_monto_alto_horas", "１２")])
def test_reglas_invalidas(client, db, tarifas, clave, valor):
    loguear_admin(client)
    r = client.post("/admin/configuracion", headers=ORIGEN, data={**reglas(**{clave: valor}), "csrf_token": csrf_actual(db, client)})
    assert r.status_code == 422
    assert configuracion.valor(db, clave) == configuracion.PARAMETROS[clave].defecto


# ── Tarifas ───────────────────────────────────────────────────────────────
def cargar(client, db, **datos):
    base = {"cuotas": "6", "comision": "4,90", "margen": "14", "vigente_desde": (hoy_argentina() + timedelta(days=3)).isoformat()}
    return client.post("/admin/configuracion/tarifas", headers=ORIGEN, data={**base, **datos, "csrf_token": csrf_actual(db, client)})


def test_cargar_tarifa_programada(client, db, tarifas):
    loguear_admin(client)
    r = cargar(client, db)
    assert r.status_code == 200 and "Tarifa de 6 cuotas cargada" in r.text
    desde = hoy_argentina() + timedelta(days=3)
    assert tarifa_vigente(db, 6).comision_mp == Decimal("0.0440")          # hoy sigue la anterior
    nueva = tarifa_vigente(db, 6, desde)
    assert (nueva.comision_mp, nueva.margen) == (Decimal("0.0490"), Decimal("0.1400"))
    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "tarifa_cargada")).one()
    assert registro.detalle["comision_mp"] == "0.0490" and registro.detalle["cuotas"] == 6


@pytest.mark.parametrize("datos", [
    {"vigente_desde": "2020-01-01"},                       # no se tocan las anteriores
    {"cuotas": "7"}, {"comision": "25"}, {"comision": "abc"}, {"margen": "60"},
    {"comision": "20", "margen": "50"},                    # desproporcionada
    {"vigente_desde": ""},
])
def test_tarifas_invalidas(client, db, tarifas, datos):
    loguear_admin(client)
    antes = len(db.scalars(select(TarjetaTarifa)).all())
    assert cargar(client, db, **datos).status_code == 422
    assert len(db.scalars(select(TarjetaTarifa)).all()) == antes


def test_tarifa_duplicada(client, db, tarifas):
    loguear_admin(client)
    cargar(client, db)
    r = cargar(client, db)
    assert r.status_code == 422 and "Ya hay una tarifa" in r.text


# ── Espera después de un rechazo ──────────────────────────────────────────
def test_espera_tras_rechazo_misma_cuenta(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    rechazar_hace(db, dias=2)
    r = enviar(client, db, **OTRA_PERSONA)
    assert r.status_code == 409 and MENSAJE_GENERICO in r.text
    assert db.scalars(select(IntentoRechazado)).one().motivo == "espera_tras_rechazo"


def test_espera_tras_rechazo_mismo_dni_otra_cuenta(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    rechazar_hace(db, dias=2)
    como(client, db, "b")
    assert MENSAJE_GENERICO in enviar(client, db).text


def test_pasada_la_espera_se_puede_volver_a_pedir(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    rechazar_hace(db, dias=8)
    assert enviar(client, db).status_code == 303


def test_espera_cero_la_desactiva(client, db, tarifas):
    configuracion.guardar(db, admin_de_prueba(db), reglas(espera_tras_rechazo_dias="0"))
    como(client, db, "a")
    enviar(client, db)
    rechazar_hace(db, dias=0)
    assert enviar(client, db).status_code == 303


def test_el_tope_va_antes_que_la_espera(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    rechazar_hace(db, dias=2)
    r = enviar(client, db, efectivo="900000")
    assert "Tu monto máximo es" in r.text and MENSAJE_GENERICO not in r.text


# ── Límite diario ─────────────────────────────────────────────────────────
def test_limite_diario(client, db, tarifas):
    configuracion.guardar(db, admin_de_prueba(db), reglas(limite_diario_solicitudes="1"))
    como(client, db, "a")
    assert enviar(client, db).status_code == 303
    como(client, db, "b")
    r = enviar(client, db, **OTRA_PERSONA)
    assert r.status_code == 409 and MENSAJE_GENERICO in r.text
    assert len(db.scalars(select(Solicitud)).all()) == 1
    assert db.scalars(select(IntentoRechazado)).one().motivo == "limite_diario"
