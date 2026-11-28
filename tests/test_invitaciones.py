"""
Invitaciones del piloto cerrado: link de un solo uso, atado a una cuenta, tope por cuenta y /admin.
"""
import time
from datetime import timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote

import pytest
from sqlalchemy import select, text

from app.models import Auditoria, IntentoRechazado, Invitacion, Solicitud, Usuario
from app.routes import auth as auth_mod
from app.services import invitaciones as servicio
from app.services.invitaciones import ResultadoUso, hash_token, usar_invitacion
from app.services.sesiones import ahora
from tests.ayudas import habilitar, nueva_invitacion, usuario_de_la_sesion
from tests.test_admin import csrf_actual, loguear_admin
from tests.test_auth import claims, loguear
from tests.test_solicitudes import enviar
from tests.test_validaciones import FORM_OK

ORIGEN = {"origin": "http://testserver"}


def login_google(client, sub, email, siguiente="/invitacion"):
    client.get(f"/auth/login?siguiente={siguiente}", follow_redirects=False)
    respuesta_google = {"access_token": "x", "userinfo": claims(sub=sub, email=email)}
    with patch.object(auth_mod.oauth.google, "authorize_access_token", AsyncMock(return_value=respuesta_google)):
        return client.get("/auth/callback?code=abc&state=xyz", follow_redirects=False)


def confirmar(client, db, csrf=True):
    datos = {"csrf_token": csrf_actual(db, client)} if csrf else {}
    return client.post("/invitacion", data=datos, headers=ORIGEN, follow_redirects=False)


def entrar_desde_link(client, token, sub="sub-cliente", email="cliente@example.com", db=None):
    """Como el navegador: abre el link sin sesión, entra con Google, vuelve a /invitacion y confirma."""
    client.get(f"/invitacion/{token}", follow_redirects=False)
    vuelta = login_google(client, sub, email)
    assert vuelta.headers["location"] == "/invitacion"
    from tests.conftest import db_actual
    return confirmar(client, db or db_actual())


def usar_con_sesion(client, db, token, csrf=True):
    client.get(f"/invitacion/{token}", follow_redirects=False)
    return confirmar(client, db, csrf=csrf)


def vencer(db, inv):
    inv.vence_en = ahora() - timedelta(seconds=1)
    db.commit()


# ── El link ───────────────────────────────────────────────────────────────
def test_abrir_el_link_no_lo_consume(client, db):
    """WhatsApp abre el link para la vista previa: no puede gastarlo."""
    inv, token = nueva_invitacion(db)
    for _ in range(3):
        r = client.get(f"/invitacion/{token}")
        assert r.status_code == 200 and "Entrar con Google" in r.text
    db.refresh(inv)
    assert inv.estado == "pendiente" and inv.usuario_id is None


def test_la_pagina_del_link_es_igual_para_un_token_valido_o_no(client, db):
    inv, token = nueva_invitacion(db)
    valido = client.get(f"/invitacion/{token}").text
    inventado = client.get(f"/invitacion/{'x' * 43}").text
    assert valido.replace(token, "T") == inventado.replace("x" * 43, "T")


def test_el_token_no_se_guarda_en_claro(db):
    inv, token = nueva_invitacion(db)
    assert inv.token_hash == hash_token(token) and len(token) >= 43
    volcado = " ".join(str(v) for v in db.execute(text("SELECT * FROM invitacion")).one())
    assert token not in volcado
    # nombre, apellido y recomendado van cifrados
    assert "Ana" not in volcado and "Pérez" not in volcado and "Marta" not in volcado


def test_entrar_desde_el_link_habilita_la_cuenta_con_su_tope(client, db):
    inv, token = nueva_invitacion(db, tope="150000")
    r = entrar_desde_link(client, token)
    assert r.status_code == 303 and r.headers["location"] == "/mis-solicitudes?aviso=habilitada"
    assert "Tu cuenta quedó habilitada" in client.get(r.headers["location"]).text
    db.refresh(inv)
    usuario = usuario_de_la_sesion(db, client)
    assert inv.estado == "usada" and inv.usuario_id == usuario.id and inv.usada_en is not None
    assert usuario.tope_efectivo == Decimal("150000")


def test_con_sesion_abierta_se_usa_con_un_post(client, db):
    loguear(client, sub="sub-cliente")
    inv, token = nueva_invitacion(db)
    pagina = client.get(f"/invitacion/{token}")
    assert "Sí, habilitar esta cuenta" in pagina.text and "ana@example.com" in pagina.text
    assert token not in pagina.text and str(pagina.url).endswith("/invitacion")  # el token sale de la URL
    r = confirmar(client, db)
    assert r.headers["location"] == "/mis-solicitudes?aviso=habilitada"
    db.refresh(inv)
    assert inv.estado == "usada"


def test_usar_con_sesion_exige_csrf(client, db):
    loguear(client, sub="sub-cliente")
    inv, token = nueva_invitacion(db)
    assert usar_con_sesion(client, db, token, csrf=False).status_code == 403
    db.refresh(inv)
    assert inv.estado == "pendiente"


@pytest.mark.parametrize("caso", ["usada_por_otra", "vencida", "revocada", "inexistente"])
def test_link_no_valido_siempre_da_el_mismo_mensaje(client, db, caso):
    inv, token = nueva_invitacion(db)
    if caso == "usada_por_otra":
        entrar_desde_link(client, token, sub="sub-primera")
        client.cookies.clear()
    elif caso == "vencida":
        vencer(db, inv)
    elif caso == "revocada":
        servicio.revocar_invitacion(db, db.scalars(select(Usuario)).first(), inv)
    elif caso == "inexistente":
        token = "y" * 43
    r = entrar_desde_link(client, token, sub="sub-segunda", email="segunda@example.com")
    assert r.headers["location"] == "/invitacion-no-valida"
    pagina = client.get("/invitacion-no-valida").text
    assert "Este link ya no es válido" in pagina and "Pedile uno nuevo a Luna" in pagina
    assert usuario_de_la_sesion(db, client).tope_efectivo is None


def test_reuso_desde_otra_cuenta_queda_registrado(client, db):
    inv, token = nueva_invitacion(db)
    entrar_desde_link(client, token, sub="sub-primera")
    client.cookies.clear()
    entrar_desde_link(client, token, sub="sub-segunda", email="segunda@example.com")
    intento = db.scalars(select(IntentoRechazado)).one()
    assert intento.motivo == "invitacion_reuso" and intento.invitacion_id == inv.id
    assert intento.usuario_id == usuario_de_la_sesion(db, client).id
    assert intento.cuil_hmac is None and intento.ip  # IP cifrada (TextoCifrado), nada en claro
    crudo = db.execute(text("SELECT ip FROM intento_rechazado")).scalar_one()
    assert crudo.startswith("gAAAAA")


def test_la_misma_cuenta_puede_volver_a_abrir_su_link(client, db):
    inv, token = nueva_invitacion(db)
    entrar_desde_link(client, token)
    r = usar_con_sesion(client, db, token)
    assert r.headers["location"] == "/mis-solicitudes?aviso=habilitada"
    assert db.scalars(select(IntentoRechazado)).first() is None


def test_cuenta_ya_habilitada_no_consume_otro_link(client, db):
    _, primero = nueva_invitacion(db)
    segunda, otro = nueva_invitacion(db, nombre="Otra")
    entrar_desde_link(client, primero)
    r = usar_con_sesion(client, db, otro)
    assert r.headers["location"] == "/mis-solicitudes?aviso=ya_habilitada"
    db.refresh(segunda)
    assert segunda.estado == "pendiente"


def test_dos_cuentas_con_el_mismo_link_gana_una_sola(client, db):
    inv, token = nueva_invitacion(db)
    a = Usuario(google_sub="a", email="a@example.com", nombre="A")
    b = Usuario(google_sub="b", email="b@example.com", nombre="B")
    db.add_all([a, b])
    db.commit()
    assert usar_invitacion(db, hash_token(token), a, "1.1.1.1") is ResultadoUso.USADA
    assert usar_invitacion(db, hash_token(token), b, "2.2.2.2") is ResultadoUso.NO_VALIDA
    db.refresh(b)
    assert b.tope_efectivo is None


def test_misma_cuenta_con_dos_links_a_la_vez_usa_uno_solo(db, monkeypatch):
    """Aunque se salteen los chequeos previos (carrera), `usuario_id` único deja una sola invitación por cuenta."""
    _, t1 = nueva_invitacion(db)
    segunda, t2 = nueva_invitacion(db, nombre="Otra")
    cuenta = Usuario(google_sub="c", email="c@example.com", nombre="C")
    db.add(cuenta)
    db.commit()
    assert usar_invitacion(db, hash_token(t1), cuenta, "1.1.1.1") is ResultadoUso.USADA
    monkeypatch.setattr(servicio, "esta_habilitado", lambda u: False)
    monkeypatch.setattr(servicio, "invitacion_de", lambda db, u: None)
    assert usar_invitacion(db, hash_token(t2), cuenta, "1.1.1.1") is ResultadoUso.YA_HABILITADA
    db.refresh(segunda)
    assert segunda.estado == "pendiente" and segunda.usuario_id is None


def test_la_cookie_temporal_lleva_solo_el_hash(client, db):
    _, token = nueva_invitacion(db)
    client.get(f"/invitacion/{token}")
    cookie = client.cookies.get("luna_oauth")
    import base64
    contenido = base64.b64decode(cookie.split(".")[0] + "==").decode(errors="ignore")
    assert token not in contenido and hash_token(token) in contenido


def test_login_de_admin_no_usa_una_invitacion_pendiente(client, db):
    inv, token = nueva_invitacion(db)
    client.get(f"/invitacion/{token}")
    loguear_admin(client)
    db.refresh(inv)
    assert inv.estado == "pendiente"


# ── Sin invitación ────────────────────────────────────────────────────────
def test_cuenta_sin_invitacion_puede_mirar_pero_no_pedir(client, db, tarifas):
    loguear(client)
    assert client.get("/").status_code == 200
    assert "Todavía no enviaste" in client.get("/mis-solicitudes").text
    r = client.get("/solicitud/nueva?efectivo=100000&cuotas=6")
    assert "El acceso es por invitación" in r.text and "Si conocés a Luna, pedile tu link" in r.text
    assert "Completá tus datos" not in r.text


def test_el_servidor_valida_la_invitacion_en_el_post(client, db, tarifas):
    loguear(client)
    r = enviar(client, db, habilitada=False)
    assert r.status_code == 403 and "El acceso es por invitación" in r.text
    assert db.scalars(select(Solicitud)).first() is None
    intento = db.scalars(select(IntentoRechazado)).one()
    assert intento.motivo == "sin_invitacion"


# ── Alertas nuevas ────────────────────────────────────────────────────────
def test_alerta_nombre_distinto_al_de_la_invitacion(client, db, tarifas):
    loguear(client)
    habilitar(db, client, nombre="Carlos", apellido="Gómez")
    enviar(client, db)
    assert [a["tipo"] for a in db.scalars(select(Solicitud)).one().alertas] == ["nombre_distinto_invitacion"]


def test_nombre_con_otras_tildes_y_mayusculas_no_alerta(client, db, tarifas):
    loguear(client)
    habilitar(db, client, nombre="ANA", apellido="perez")
    enviar(client, db)  # FORM_OK: "Ana María" "Pérez"
    assert db.scalars(select(Solicitud)).one().alertas == []


def test_alerta_otro_cuil_desde_la_misma_cuenta(client, db, tarifas):
    loguear(client)
    enviar(client, db)
    db.execute(text("UPDATE solicitud SET estado='rechazada'"))
    db.commit()
    enviar(client, db, dni="12345678", cuil="20123456786")
    nueva = db.scalars(select(Solicitud).where(Solicitud.estado == "enviada")).one()
    assert "cuil_distinto_misma_cuenta" in {a["tipo"] for a in nueva.alertas}


# ── Indexado ──────────────────────────────────────────────────────────────
def test_robots_y_noindex(client):
    r = client.get("/robots.txt")
    assert r.status_code == 200 and "Disallow: /" in r.text
    assert '<meta name="robots" content="noindex, nofollow">' in client.get("/").text


# ── /admin: invitaciones ──────────────────────────────────────────────────
FORM_INVITACION = {"nombre": "Ana María", "apellido": "Pérez", "recomendado_por_texto": "Marta (clienta)",
                   "recomendado_por_usuario_id": "", "tope": "200.000", "nota": "Conocida de Marta"}


def crear_desde_admin(client, db, **cambios):
    datos = {**FORM_INVITACION, **cambios, "csrf_token": csrf_actual(db, client)}
    return client.post("/admin/invitaciones", data=datos, headers=ORIGEN)


def token_del_link(html: str) -> str:
    inicio = html.index("/invitacion/") + len("/invitacion/")
    return html[inicio:html.index('"', inicio)]


def test_invitaciones_exige_admin(client, db):
    assert client.get("/admin/invitaciones", follow_redirects=False).headers["location"] == "/admin/login"
    loguear(client)
    r = client.post("/admin/invitaciones", data={**FORM_INVITACION, "csrf_token": csrf_actual(db, client)}, headers=ORIGEN)
    assert r.status_code == 403
    assert db.scalars(select(Invitacion)).first() is None


def test_admin_crea_invitacion_y_ve_el_link_una_sola_vez(client, db):
    loguear_admin(client)
    r = crear_desde_admin(client, db)
    assert r.status_code == 200 and "Copiar link" in r.text and "Abrir WhatsApp" in r.text
    token = token_del_link(r.text)
    inv = db.scalars(select(Invitacion)).one()
    assert inv.token_hash == hash_token(token) and inv.tope == Decimal("200000")
    assert client.get("/admin/invitaciones").text.count(token) == 0  # no se vuelve a mostrar

    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "invitacion_creada")).one()
    assert registro.objeto_id == str(inv.id) and registro.detalle["tope"] == "200000"
    assert "Ana" not in str(registro.detalle) and "Marta" not in str(registro.detalle)


def test_el_mensaje_de_whatsapp_no_lleva_datos_personales(client, db):
    loguear_admin(client)
    r = crear_desde_admin(client, db)
    inicio = r.text.index("https://wa.me/?text=")
    mensaje = unquote(r.text[inicio:r.text.index('"', inicio)])
    assert "/invitacion/" in mensaje and "Luna nunca te pide pagos por adelantado" in mensaje
    assert "Ana" not in mensaje and "Pérez" not in mensaje and "Marta" not in mensaje


def test_el_link_creado_en_admin_funciona(client, db):
    loguear_admin(client)
    token = token_del_link(crear_desde_admin(client, db).text)
    client.cookies.clear()
    assert entrar_desde_link(client, token).headers["location"] == "/mis-solicitudes?aviso=habilitada"


@pytest.mark.parametrize("campo,valor", [
    ("nombre", ""), ("nombre", "<b>Ana</b>"), ("apellido", "=SUMA(1)"),
    ("tope", "5000000"), ("tope", "0"), ("tope", "abc"),
    ("recomendado_por_texto", ""),           # sin texto y sin cliente elegido
    ("recomendado_por_texto", "=HYPERLINK(1)"),
    ("recomendado_por_usuario_id", "no-es-uuid"),
    ("nota", "x" * 501),
])
def test_validacion_del_formulario_de_invitacion(client, db, campo, valor):
    loguear_admin(client)
    r = crear_desde_admin(client, db, **{campo: valor})
    assert r.status_code == 422
    assert db.scalars(select(Invitacion)).first() is None


def test_recomendado_por_un_cliente_existente_y_cadena(client, db):
    # A (recomendada por texto) → B (por A) → C (por B)
    inv_a, token_a = nueva_invitacion(db, nombre="Ana")
    entrar_desde_link(client, token_a, sub="sub-a", email="a@example.com")
    usuario_a = usuario_de_la_sesion(db, client)
    client.cookies.clear()
    inv_b, token_b = nueva_invitacion(db, nombre="Berta", recomendado="", recomendado_por_usuario_id=usuario_a.id)
    entrar_desde_link(client, token_b, sub="sub-b", email="b@example.com")
    usuario_b = usuario_de_la_sesion(db, client)
    client.cookies.clear()

    loguear_admin(client)
    r = crear_desde_admin(client, db, nombre="Carla", recomendado_por_texto="", recomendado_por_usuario_id=str(usuario_b.id))
    assert r.status_code == 200
    inv_c = db.scalars(select(Invitacion).where(Invitacion.recomendado_por_usuario_id == usuario_b.id)).one()
    assert [i.id for i in servicio.cadena_recomendaciones(db, inv_c)] == [inv_b.id, inv_a.id]
    assert "Berta Pérez ← Ana Pérez" in r.text


def test_recomendado_por_una_cuenta_sin_invitacion_no_vale(client, db):
    otra = Usuario(google_sub="x", email="x@example.com", nombre="X")
    db.add(otra)
    db.commit()
    loguear_admin(client)
    r = crear_desde_admin(client, db, recomendado_por_texto="", recomendado_por_usuario_id=str(otra.id))
    assert r.status_code == 422


def test_revocar_invitacion_pendiente(client, db):
    inv, token = nueva_invitacion(db)
    loguear_admin(client)
    r = client.post(f"/admin/invitaciones/{inv.id}/revocar", data={"csrf_token": csrf_actual(db, client)}, headers=ORIGEN)
    assert r.status_code == 200 and "Invitación revocada" in r.text
    db.refresh(inv)
    assert inv.estado == "revocada" and inv.revocada_en is not None
    assert db.scalars(select(Auditoria).where(Auditoria.accion == "invitacion_revocada")).one().objeto_id == str(inv.id)


def test_no_se_revoca_una_invitacion_usada(client, db):
    inv, token = nueva_invitacion(db)
    entrar_desde_link(client, token)
    client.cookies.clear()
    loguear_admin(client)
    r = client.post(f"/admin/invitaciones/{inv.id}/revocar", data={"csrf_token": csrf_actual(db, client)}, headers=ORIGEN)
    assert r.status_code == 409
    db.refresh(inv)
    assert inv.estado == "usada"


def test_editar_tope_de_la_cuenta(client, db):
    inv, token = nueva_invitacion(db, tope="100000")
    entrar_desde_link(client, token)
    cliente = usuario_de_la_sesion(db, client)
    client.cookies.clear()
    loguear_admin(client)
    r = client.post(f"/admin/invitaciones/{inv.id}/tope", data={"tope": "250000", "csrf_token": csrf_actual(db, client)},
                    headers=ORIGEN)
    assert r.status_code == 200 and "Tope actualizado a $250.000" in r.text
    db.refresh(cliente)
    db.refresh(inv)
    assert cliente.tope_efectivo == Decimal("250000") and inv.tope == Decimal("100000")
    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "tope_editado")).one()
    assert registro.objeto_tipo == "usuario" and registro.detalle == {"anterior": "100000.00", "nuevo": "250000", "rehabilitada": False}


def test_editar_tope_de_una_invitacion_pendiente(client, db):
    inv, _ = nueva_invitacion(db, tope="100000")
    loguear_admin(client)
    client.post(f"/admin/invitaciones/{inv.id}/tope", data={"tope": "120000", "csrf_token": csrf_actual(db, client)},
                headers=ORIGEN)
    db.refresh(inv)
    assert inv.tope == Decimal("120000")


@pytest.mark.parametrize("tope", ["0", "99999999", "abc", ""])
def test_editar_tope_invalido(client, db, tope):
    inv, _ = nueva_invitacion(db, tope="100000")
    loguear_admin(client)
    r = client.post(f"/admin/invitaciones/{inv.id}/tope", data={"tope": tope, "csrf_token": csrf_actual(db, client)},
                    headers=ORIGEN)
    assert r.status_code == 422
    db.refresh(inv)
    assert inv.tope == Decimal("100000")


def test_acciones_de_admin_sin_csrf_o_de_cliente(client, db):
    inv, _ = nueva_invitacion(db)
    loguear_admin(client)
    assert client.post(f"/admin/invitaciones/{inv.id}/revocar", data={}, headers=ORIGEN).status_code == 403
    client.cookies.clear()
    loguear(client)
    r = client.post(f"/admin/invitaciones/{inv.id}/revocar", data={"csrf_token": csrf_actual(db, client)}, headers=ORIGEN)
    assert r.status_code == 403
    db.refresh(inv)
    assert inv.estado == "pendiente"


def test_lista_muestra_estado_vencida_y_reusos(client, db):
    vieja, _ = nueva_invitacion(db, nombre="Vieja")
    vencer(db, vieja)
    usada, token = nueva_invitacion(db, nombre="Usada")
    entrar_desde_link(client, token, sub="sub-1")
    client.cookies.clear()
    entrar_desde_link(client, token, sub="sub-2", email="dos@example.com")
    client.cookies.clear()
    loguear_admin(client)
    pagina = client.get("/admin/invitaciones").text
    assert "Vencida" in pagina and "Usada" in pagina
    assert "Alguien intentó usar este link desde otra cuenta (1 vez)" in pagina


def test_admin_404_con_id_invalido(client, db):
    loguear_admin(client)
    csrf = csrf_actual(db, client)
    for invitacion_id in ("no-es-uuid", "00000000-0000-0000-0000-000000000000"):
        r = client.post(f"/admin/invitaciones/{invitacion_id}/revocar", data={"csrf_token": csrf}, headers=ORIGEN)
        assert r.status_code == 404


# ── Arreglos de la revisión ───────────────────────────────────────────────
def test_el_login_no_consume_la_invitacion_sin_confirmar(client, db):
    """Seguridad: alguien abre su link en un navegador ajeno y no entra; la próxima persona que entra ahí
    (por el login normal) no queda atada a esa invitación."""
    inv, token = nueva_invitacion(db)
    client.get(f"/invitacion/{token}", follow_redirects=False)
    r = login_google(client, "sub-duena-del-navegador", "duena@example.com", siguiente="/")
    assert r.headers["location"] == "/"
    db.refresh(inv)
    assert inv.estado == "pendiente" and usuario_de_la_sesion(db, client).tope_efectivo is None
    # Un login que no empezó en la invitación descarta el link pendiente.
    assert client.get("/invitacion", follow_redirects=False).headers["location"] == "/invitacion-no-valida"


def test_desde_la_invitacion_se_ve_la_cuenta_antes_de_confirmar(client, db):
    inv, token = nueva_invitacion(db)
    client.get(f"/invitacion/{token}", follow_redirects=False)
    login_google(client, "sub-x", "x@example.com")
    pagina = client.get("/invitacion").text
    assert "x@example.com" in pagina and "Si no esperabas un link de Luna, no lo aceptes" in pagina
    db.refresh(inv)
    assert inv.estado == "pendiente"


def test_la_invitacion_pendiente_vence_a_los_10_minutos(client, db, monkeypatch):
    import app.routes.invitaciones as rutas
    inv, token = nueva_invitacion(db)
    client.get(f"/invitacion/{token}", follow_redirects=False)
    ahora_real = time.time()
    monkeypatch.setattr(rutas.time, "time", lambda: ahora_real + 601)
    assert client.get("/invitacion", follow_redirects=False).headers["location"] == "/invitacion-no-valida"
    loguear(client, sub="sub-tarde")
    assert confirmar(client, db).headers["location"] == "/invitacion-no-valida"
    db.refresh(inv)
    assert inv.estado == "pendiente"


def test_sin_link_abierto_no_hay_nada_que_confirmar(client, db):
    loguear(client)
    assert confirmar(client, db).headers["location"] == "/invitacion-no-valida"
    assert client.get("/invitacion", follow_redirects=False).headers["location"] == "/invitacion-no-valida"


def test_la_sesion_del_panel_no_usa_invitaciones_ni_pide(client, db, tarifas):
    inv, token = nueva_invitacion(db)
    loguear_admin(client)
    client.get(f"/invitacion/{token}", follow_redirects=False)
    assert confirmar(client, db).status_code == 403
    assert client.get("/solicitud/nueva?efectivo=100000&cuotas=6", headers={"accept": "text/html"}).status_code == 403
    db.refresh(inv)
    assert inv.estado == "pendiente"


@pytest.mark.parametrize("caso", ["vencida", "revocada", "inexistente"])
def test_links_que_no_sirven_quedan_registrados(client, db, caso):
    inv, token = nueva_invitacion(db)
    if caso == "vencida":
        vencer(db, inv)
    elif caso == "revocada":
        servicio.revocar_invitacion(db, db.scalars(select(Usuario)).first(), inv)
    else:
        token = "z" * 43
    entrar_desde_link(client, token)
    intento = db.scalars(select(IntentoRechazado)).one()
    assert intento.motivo == "invitacion_no_valida" and intento.ip_hmac
    assert intento.invitacion_id == (None if caso == "inexistente" else inv.id)


def test_cuenta_habilitada_que_junta_links_queda_registrada(client, db):
    _, primero = nueva_invitacion(db)
    ajena, otro = nueva_invitacion(db, nombre="Otra")
    entrar_desde_link(client, primero)
    usar_con_sesion(client, db, otro)
    intento = db.scalars(select(IntentoRechazado)).one()
    assert intento.motivo == "invitacion_cuenta_ya_habilitada" and intento.invitacion_id == ajena.id


# ── Deshabilitar una cuenta ───────────────────────────────────────────────
def _cuenta_habilitada(client, db, tope="150000"):
    inv, token = nueva_invitacion(db, tope=tope)
    entrar_desde_link(client, token)
    cuenta = usuario_de_la_sesion(db, client)
    client.cookies.clear()
    loguear_admin(client)
    return inv, cuenta


def _admin(db):
    return db.scalars(select(Usuario).where(Usuario.google_sub == "sub-luna")).one()


def test_luna_deshabilita_una_cuenta(client, db, tarifas):
    inv, cuenta = _cuenta_habilitada(client, db)
    r = client.post(f"/admin/invitaciones/{inv.id}/deshabilitar",
                    data={"nota": "El link lo usó otra persona", "csrf_token": csrf_actual(db, client)}, headers=ORIGEN)
    assert r.status_code == 200 and "Cuenta deshabilitada" in r.text and "El link lo usó otra persona" in r.text
    db.refresh(cuenta)
    assert cuenta.tope_efectivo is None and cuenta.deshabilitada_en is not None
    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "cuenta_deshabilitada")).one()
    assert registro.detalle == {"tope_anterior": "150000.00"} and registro.objeto_id == str(cuenta.id)
    crudo = db.execute(text("SELECT nota_deshabilitacion FROM usuario WHERE id = :id"), {"id": cuenta.id.hex}).scalar_one()
    assert crudo.startswith("gAAAAA")  # la nota va cifrada en la cuenta, no en la auditoría


def test_cuenta_deshabilitada_no_puede_pedir_ni_rehabilitarse_con_otro_link(client, db, tarifas):
    inv, cuenta = _cuenta_habilitada(client, db)
    servicio.deshabilitar_cuenta(db, _admin(db), inv, "Reenviado")
    client.cookies.clear()
    login_google(client, "sub-cliente", "cliente@example.com", siguiente="/")
    assert "El acceso es por invitación" in client.get("/solicitud/nueva?efectivo=100000&cuotas=6").text
    _, otro = nueva_invitacion(db, nombre="Otra")
    assert usar_con_sesion(client, db, otro).headers["location"] == "/invitacion-no-valida"
    db.refresh(cuenta)
    assert cuenta.tope_efectivo is None


def test_luna_rehabilita_poniendo_un_tope(client, db):
    inv, cuenta = _cuenta_habilitada(client, db)
    csrf = csrf_actual(db, client)
    client.post(f"/admin/invitaciones/{inv.id}/deshabilitar", data={"nota": "Duda", "csrf_token": csrf}, headers=ORIGEN)
    r = client.post(f"/admin/invitaciones/{inv.id}/tope", data={"tope": "90000", "csrf_token": csrf}, headers=ORIGEN)
    assert r.status_code == 200
    db.refresh(cuenta)
    assert cuenta.tope_efectivo == Decimal("90000") and cuenta.deshabilitada_en is None
    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "tope_editado")).one()
    assert registro.detalle["rehabilitada"] is True


@pytest.mark.parametrize("nota", ["", "   ", "=CMD()"])
def test_deshabilitar_exige_motivo(client, db, nota):
    inv, cuenta = _cuenta_habilitada(client, db)
    r = client.post(f"/admin/invitaciones/{inv.id}/deshabilitar",
                    data={"nota": nota, "csrf_token": csrf_actual(db, client)}, headers=ORIGEN)
    assert r.status_code == 422
    db.refresh(cuenta)
    assert cuenta.tope_efectivo == Decimal("150000")


def test_no_se_deshabilita_una_invitacion_pendiente(client, db):
    inv, _ = nueva_invitacion(db)
    loguear_admin(client)
    r = client.post(f"/admin/invitaciones/{inv.id}/deshabilitar",
                    data={"nota": "x", "csrf_token": csrf_actual(db, client)}, headers=ORIGEN)
    assert r.status_code == 422


def test_tope_de_invitacion_vencida_no_se_edita(client, db):
    inv, _ = nueva_invitacion(db, tope="100000")
    vencer(db, inv)
    loguear_admin(client)
    r = client.post(f"/admin/invitaciones/{inv.id}/tope",
                    data={"tope": "120000", "csrf_token": csrf_actual(db, client)}, headers=ORIGEN)
    assert r.status_code == 422
    db.refresh(inv)
    assert inv.tope == Decimal("100000")


def test_si_la_usan_mientras_luna_edita_el_tope_va_a_la_cuenta(db):
    """Carrera: Luna edita una invitación que justo se usó: el tope nuevo va a la cuenta, no a la invitación."""
    inv, token = nueva_invitacion(db, tope="100000")
    cuenta = Usuario(google_sub="c", email="c@example.com", nombre="C")
    db.add(cuenta)
    db.commit()
    db.execute(text("UPDATE invitacion SET estado='usada', usuario_id=:u"), {"u": cuenta.id.hex})
    db.execute(text("UPDATE usuario SET tope_efectivo=100000 WHERE id=:u"), {"u": cuenta.id.hex})
    db.commit()
    inv.estado = "pendiente"  # el objeto en memoria todavía cree que está pendiente
    servicio.editar_tope(db, _admin(db), inv, "70000")
    db.refresh(cuenta)
    db.refresh(inv)
    assert cuenta.tope_efectivo == Decimal("70000") and inv.tope == Decimal("100000")


def test_no_es_para_mi_descarta_el_link(client, db):
    inv, token = nueva_invitacion(db)
    loguear(client)
    client.get(f"/invitacion/{token}", follow_redirects=False)
    r = client.post("/invitacion/descartar", data={"csrf_token": csrf_actual(db, client)}, headers=ORIGEN,
                    follow_redirects=False)
    assert r.headers["location"] == "/"
    assert confirmar(client, db).headers["location"] == "/invitacion-no-valida"
    db.refresh(inv)
    assert inv.estado == "pendiente"


def test_logout_descarta_el_link_pendiente(client, db):
    _, token = nueva_invitacion(db)
    loguear(client)
    client.get(f"/invitacion/{token}", follow_redirects=False)
    r = client.post("/auth/logout", data={"csrf_token": csrf_actual(db, client)}, headers=ORIGEN, follow_redirects=False)
    assert r.headers["clear-site-data"] == '"cache"'
    assert client.get("/invitacion", follow_redirects=False).headers["location"] == "/invitacion-no-valida"


def test_cuenta_deshabilitada_que_prueba_otro_link_tiene_motivo_propio(client, db):
    inv, cuenta = _cuenta_habilitada(client, db)
    servicio.deshabilitar_cuenta(db, _admin(db), inv, "Reenviado")
    client.cookies.clear()
    login_google(client, "sub-cliente", "cliente@example.com", siguiente="/")
    _, otro = nueva_invitacion(db, nombre="Otra")
    usar_con_sesion(client, db, otro)
    motivos = [i.motivo for i in db.scalars(select(IntentoRechazado))]
    assert motivos == ["invitacion_cuenta_deshabilitada"]


def test_al_rehabilitar_queda_el_ultimo_motivo(client, db):
    inv, cuenta = _cuenta_habilitada(client, db)
    servicio.deshabilitar_cuenta(db, _admin(db), inv, "Lo usó el hermano")
    servicio.editar_tope(db, _admin(db), inv, "80000")
    db.refresh(cuenta)
    assert cuenta.deshabilitada_en is None and cuenta.nota_deshabilitacion == "Lo usó el hermano"
