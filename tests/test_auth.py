"""
Login con Google: se simula la respuesta de Google (no hay red en los tests).
Authlib ya valida state/PKCE/firma/aud/nonce; acá se prueba lo nuestro: iss, email_verified,
sesión en servidor, regeneración, expiración, logout y CSRF.
"""
from datetime import timedelta
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app.core.config import COOKIE_SESION
from app.models import Sesion, Usuario
from app.routes import auth as auth_mod
from app.services import sesiones

ORIGEN = {"origin": "http://testserver"}


def claims(**extra):
    base = {
        "iss": "https://accounts.google.com",
        "sub": "1234567890",
        "email": "ana@example.com",
        "email_verified": True,
        "name": "Ana Pérez",
    }
    base.update(extra)
    return base


def loguear(client, **extra_claims):
    token = {"access_token": "x", "userinfo": claims(**extra_claims)}
    with patch.object(auth_mod.oauth.google, "authorize_access_token", AsyncMock(return_value=token)):
        return client.get("/auth/callback?code=abc&state=xyz", follow_redirects=False)


def csrf_de(db):
    return db.scalars(select(Sesion).where(Sesion.revocada.is_(False))).first().csrf_token


def test_login_redirige_a_google_con_pkce_y_nonce(client):
    r = client.get("/auth/login", follow_redirects=False)
    assert r.status_code == 302
    url = urlsplit(r.headers["location"])
    assert url.netloc == "accounts.google.com"
    q = parse_qs(url.query)
    assert q["client_id"] == ["test-client.apps.googleusercontent.com"]
    assert q["redirect_uri"] == ["http://testserver/auth/callback"]
    assert q["code_challenge_method"] == ["S256"]
    assert "nonce" in q and "state" in q
    assert set(q["scope"][0].split()) == {"openid", "email", "profile"}


def test_callback_crea_usuario_y_sesion(client, db):
    r = loguear(client)
    assert r.status_code == 303
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_SESION}=")
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie.replace("samesite", "SameSite")

    usuario = db.scalars(select(Usuario)).one()
    assert usuario.google_sub == "1234567890" and usuario.email == "ana@example.com"
    sesion = db.scalars(select(Sesion)).one()
    token = client.cookies.get(COOKIE_SESION)
    assert token and sesion.token_hash != token and len(sesion.token_hash) == 64  # se guarda el hash

    pagina = client.get("/")
    assert "Hola, Ana" in pagina.text
    assert "Continuar con Google" not in pagina.text


def test_mismo_sub_no_duplica_usuario_y_actualiza_email(client, db):
    loguear(client)
    loguear(client, email="ana.nueva@example.com")
    usuarios = db.scalars(select(Usuario)).all()
    assert len(usuarios) == 1 and usuarios[0].email == "ana.nueva@example.com"


def test_relogin_regenera_sesion_y_revoca_la_anterior(client, db):
    loguear(client)
    primera = client.cookies.get(COOKIE_SESION)
    loguear(client)
    segunda = client.cookies.get(COOKIE_SESION)
    assert primera != segunda
    estados = sorted(s.revocada for s in db.scalars(select(Sesion)).all())
    assert estados == [False, True]


@pytest.mark.parametrize("extra", [
    {"email_verified": False},
    {"email_verified": "true"},  # string no cuenta
    {"iss": "https://evil.example.com"},
    {"sub": ""},
])
def test_callback_rechaza_claims_invalidos(client, db, extra):
    r = loguear(client, **extra)
    assert r.status_code in (400, 403)
    assert COOKIE_SESION not in r.headers.get("set-cookie", "")
    assert db.scalars(select(Sesion)).first() is None


def test_callback_con_error_de_google(client):
    r = client.get("/auth/callback?error=access_denied")
    assert r.status_code == 400
    assert "No se completó" in r.text


def test_callback_oauth_error(client):
    with patch.object(auth_mod.oauth.google, "authorize_access_token",
                      AsyncMock(side_effect=auth_mod.OAuthError(error="mismatching_state"))):
        r = client.get("/auth/callback?code=abc&state=otro")
    assert r.status_code == 400


def test_logout_revoca_sesion(client, db):
    loguear(client)
    r = client.post("/auth/logout", data={"csrf_token": csrf_de(db)}, headers=ORIGEN, follow_redirects=False)
    assert r.status_code == 303
    assert db.scalars(select(Sesion)).one().revocada is True
    assert "Continuar con Google" in client.get("/").text


def test_logout_sin_csrf_es_403(client, db):
    loguear(client)
    assert client.post("/auth/logout", data={}, headers=ORIGEN).status_code == 403
    assert client.post("/auth/logout", data={"csrf_token": "falso"}, headers=ORIGEN).status_code == 403
    assert db.scalars(select(Sesion)).one().revocada is False


def test_logout_con_origen_ajeno_es_403(client, db):
    loguear(client)
    r = client.post("/auth/logout", data={"csrf_token": csrf_de(db)}, headers={"origin": "https://evil.example.com"})
    assert r.status_code == 403


def test_logout_csrf_por_header_htmx(client, db):
    loguear(client)
    r = client.post("/auth/logout", headers={**ORIGEN, "x-csrf-token": csrf_de(db)}, follow_redirects=False)
    assert r.status_code == 303


def test_logout_sin_sesion_es_401(client):
    assert client.post("/auth/logout", headers=ORIGEN).status_code == 401


def test_sesion_vence_por_inactividad(client, db):
    loguear(client)
    sesion = db.scalars(select(Sesion)).one()
    sesion.ultimo_uso = sesiones.ahora() - timedelta(minutes=31)
    db.commit()
    assert "Continuar con Google" in client.get("/").text
    db.refresh(sesion)
    assert sesion.revocada is True


def test_sesion_vence_por_tiempo_absoluto(client, db):
    loguear(client)
    sesion = db.scalars(select(Sesion)).one()
    sesion.expira_en = sesiones.ahora() - timedelta(seconds=1)
    db.commit()
    assert "Continuar con Google" in client.get("/").text


def test_cookie_inventada_no_da_sesion(client):
    client.cookies.set(COOKIE_SESION, "inventada")
    assert "Continuar con Google" in client.get("/").text
