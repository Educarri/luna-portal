"""
Acceso a /admin: allowlist por `sub`, auth_time (opcional), sesión corta y auditoría.
Se simula la respuesta de Google como en test_auth.py.
"""
import time
from datetime import timedelta
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app.core.config import COOKIE_SESION
from app.models import Auditoria, Sesion, Usuario
from app.routes import auth as auth_mod
from app.services import sesiones
from tests.test_auth import claims, loguear

ORIGEN = {"origin": "http://testserver"}
SUB_ADMIN = "sub-luna"


def loguear_admin(client, sub=SUB_ADMIN, auth_time="ahora", **extra):
    """Como lo haría el navegador: /admin/login (marca el modo admin) y el callback de Google."""
    inicio = client.get("/admin/login", follow_redirects=False)
    state = parse_qs(urlsplit(inicio.headers["location"]).query)["state"][0]
    if auth_time == "ahora":
        auth_time = int(time.time()) - 60
    datos = claims(sub=sub, email="luna@example.com", name="Luna", **extra)
    if auth_time is not None:
        datos["auth_time"] = auth_time
    token = {"access_token": "x", "userinfo": datos}
    with patch.object(auth_mod.oauth.google, "authorize_access_token", AsyncMock(return_value=token)):
        return client.get(f"/auth/callback?code=abc&state={state}", follow_redirects=False)


def csrf_actual(db, client):
    token = client.cookies.get(COOKIE_SESION)
    return db.scalars(select(Sesion).where(Sesion.token_hash == sesiones._hash(token))).one().csrf_token


# ── Login del panel ───────────────────────────────────────────────────────
def test_login_admin_pide_max_age_a_google(client):
    r = client.get("/admin/login", follow_redirects=False)
    assert r.status_code == 302
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["max_age"] == ["43200"] and q["prompt"] == ["select_account"]


def test_admin_entra_al_panel_y_queda_auditado(client, db):
    r = loguear_admin(client)
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    sesion = db.scalars(select(Sesion)).one()
    assert sesion.es_admin is True and sesion.auth_time is not None
    duracion = sesiones._aware(sesion.expira_en) - sesiones._aware(sesion.creada_en)
    assert duracion == timedelta(hours=4)
    assert "max-age=14400" in r.headers["set-cookie"].lower()

    panel = client.get("/admin")
    assert panel.status_code == 200 and "Panel de Luna" in panel.text
    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "admin_login")).one()
    assert registro.actor_id == sesion.usuario_id
    # El inicio muestra la bandeja con nombres: la vista queda auditada (Ley 25.326).
    vista = db.scalars(select(Auditoria).where(Auditoria.accion == "vista")).one()
    assert vista.actor_id == sesion.usuario_id


def test_cuenta_fuera_de_la_allowlist_no_entra_ni_deja_rastro(client, db):
    r = loguear_admin(client, sub="sub-cualquiera")
    assert r.status_code == 403 and "no tiene acceso" in r.text
    assert db.scalars(select(Sesion)).first() is None
    assert db.scalars(select(Usuario)).first() is None


def test_sin_auth_time_entra_como_hace_google(client, db):
    """Google no manda auth_time: el login del panel igual funciona y la sesión dura lo normal."""
    r = loguear_admin(client, auth_time=None)
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    sesion = db.scalars(select(Sesion)).one()
    assert sesion.es_admin is True and sesion.auth_time is None
    assert sesiones._aware(sesion.expira_en) - sesiones._aware(sesion.creada_en) == timedelta(hours=4)


@pytest.mark.parametrize("auth_time", [
    int(time.time()) - 13 * 3600,           # login de hace más de 12 h
    int(time.time()) + 3600,                # en el futuro
    "1700000000",                           # string, no número
    True,                                   # bool no cuenta como int
])
def test_auth_time_invalido_o_viejo_no_entra(client, db, auth_time):
    r = loguear_admin(client, auth_time=auth_time)
    assert r.status_code == 403
    assert db.scalars(select(Sesion)).first() is None


def test_login_normal_de_luna_no_abre_el_panel(client, db):
    loguear(client, sub=SUB_ADMIN)
    assert db.scalars(select(Sesion)).one().es_admin is False
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"


def test_cliente_comun_es_mandado_al_login_del_panel(client):
    loguear(client)
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/login"


def test_sin_sesion_va_al_login_del_panel(client):
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"


def test_admin_dado_de_baja_pierde_el_acceso_en_el_acto(client, monkeypatch):
    loguear_admin(client)
    assert client.get("/admin").status_code == 200
    monkeypatch.setattr("app.core.deps.ADMIN_SUBS", frozenset({"sub-otra-admin"}))
    r = client.get("/admin", headers={"accept": "text/html"})
    assert r.status_code == 403


def test_modo_admin_no_queda_pegado_para_el_login_siguiente(client, db):
    """Si se abandona /admin/login y después se entra por el login normal, la sesión no es de admin."""
    client.get("/admin/login", follow_redirects=False)
    client.get("/auth/login", follow_redirects=False)
    token = {"access_token": "x", "userinfo": {**claims(sub=SUB_ADMIN), "auth_time": int(time.time())}}
    with patch.object(auth_mod.oauth.google, "authorize_access_token", AsyncMock(return_value=token)):
        client.get("/auth/callback?code=abc&state=xyz", follow_redirects=False)
    assert db.scalars(select(Sesion)).one().es_admin is False


# ── Duración de la sesión de admin ────────────────────────────────────────
def test_sesion_admin_vence_a_los_30_minutos_sin_uso(client, db):
    loguear_admin(client)
    sesion = db.scalars(select(Sesion)).one()
    sesion.ultimo_uso = sesiones.ahora() - timedelta(minutes=31)
    db.commit()
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/login"


def test_sesion_admin_sigue_viva_con_uso(client, db):
    loguear_admin(client)
    sesion = db.scalars(select(Sesion)).one()
    sesion.ultimo_uso = sesiones.ahora() - timedelta(minutes=29)
    db.commit()
    assert client.get("/admin").status_code == 200


def test_sesion_admin_vence_a_las_4_horas(client, db):
    loguear_admin(client)
    sesion = db.scalars(select(Sesion)).one()
    sesion.expira_en = sesiones.ahora() - timedelta(seconds=1)
    db.commit()
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/login"


def test_sesion_de_cliente_mantiene_sus_tiempos(client, db):
    loguear(client)
    sesion = db.scalars(select(Sesion)).one()
    assert sesiones._aware(sesion.expira_en) - sesiones._aware(sesion.creada_en) == timedelta(hours=12)


def test_encabezado_del_admin_muestra_el_panel(client):
    loguear_admin(client)
    pagina = client.get("/admin").text
    assert 'href="/admin" class="p-marca"' in pagina and "Panel de Luna" in pagina


def test_logout_del_admin(client, db):
    loguear_admin(client)
    r = client.post("/auth/logout", data={"csrf_token": csrf_actual(db, client)}, headers=ORIGEN, follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/login"


# ── Arreglos de la revisión ───────────────────────────────────────────────
def test_modo_admin_atado_al_state_de_su_flujo(client, db):
    """Un /admin/login abierto (por ejemplo desde otro sitio) no convierte en admin otro callback."""
    client.get("/admin/login", follow_redirects=False)
    token = {"access_token": "x", "userinfo": {**claims(sub=SUB_ADMIN), "auth_time": int(time.time())}}
    with patch.object(auth_mod.oauth.google, "authorize_access_token", AsyncMock(return_value=token)):
        client.get("/auth/callback?code=abc&state=otro-state", follow_redirects=False)
    assert db.scalars(select(Sesion)).one().es_admin is False


def test_sesion_admin_no_dura_mas_de_12_horas_desde_la_contrasena(client, db):
    loguear_admin(client, auth_time=int(time.time()) - 10 * 3600)  # puso la contraseña hace 10 h
    sesion = db.scalars(select(Sesion)).one()
    restante = sesiones._aware(sesion.expira_en) - sesiones.ahora()
    assert timedelta(hours=1, minutes=55) < restante <= timedelta(hours=2)


def test_logout_del_admin_queda_auditado(client, db):
    loguear_admin(client)
    client.post("/auth/logout", data={"csrf_token": csrf_actual(db, client)}, headers=ORIGEN)
    acciones = [a.accion for a in db.scalars(select(Auditoria).order_by(Auditoria.creado_en))]
    assert acciones == ["admin_login", "admin_logout"]
