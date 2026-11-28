from datetime import date
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select, text

from app.core.config import COOKIE_SESION
from app.models import IntentoRechazado, Sesion, Solicitud, Usuario
from app.services.solicitudes import MENSAJE_EN_CURSO, MENSAJE_GENERICO
from tests.ayudas import habilitar, usuario_de_la_sesion
from tests.test_auth import loguear
from tests.test_validaciones import FORM_OK

ORIGEN = {"origin": "http://testserver"}


def csrf(db, client):
    from app.services.sesiones import _hash
    token = client.cookies.get(COOKIE_SESION)
    return db.scalars(select(Sesion).where(Sesion.token_hash == _hash(token))).one().csrf_token


def enviar(client, db, efectivo="100000", cuotas="6", habilitada=True, **cambios):
    if habilitada:
        habilitar(db, client)
    datos = {**FORM_OK, **cambios, "efectivo": efectivo, "cuotas": cuotas, "csrf_token": csrf(db, client)}
    return client.post("/solicitud", data=datos, headers=ORIGEN, follow_redirects=False)


@pytest.fixture
def logueado(client, db, tarifas):
    loguear(client)
    habilitar(db, client)
    return client


# ── Acceso ────────────────────────────────────────────────────────────────
def test_resultado_del_simulador_ofrece_solicitar(client, tarifas):
    r = client.get("/simular", params={"efectivo": "100000", "cuotas": "6"})
    assert "/solicitud/nueva?efectivo=100000&amp;cuotas=6" in r.text


def test_nueva_sin_sesion_va_al_login_y_vuelve(client, tarifas):
    r = client.get("/solicitud/nueva?efectivo=100000&cuotas=6", follow_redirects=False)
    assert r.status_code == 303
    destino = parse_qs(urlsplit(r.headers["location"]).query)["siguiente"][0]
    assert destino == "/solicitud/nueva?efectivo=100000&cuotas=6"

    client.get(r.headers["location"], follow_redirects=False)  # /auth/login guarda el destino
    vuelta = loguear(client)
    assert vuelta.headers["location"] == "/solicitud/nueva?efectivo=100000&cuotas=6"


@pytest.mark.parametrize("siguiente", ["https://evil.example.com", "//evil.example.com", "/\\evil.com", "/admin", "/solicitud/..//x"])
def test_login_no_redirige_afuera(client, siguiente):
    client.get("/auth/login", params={"siguiente": siguiente}, follow_redirects=False)
    assert loguear(client).headers["location"] == "/"


def test_formulario_muestra_simulacion_recalculada(logueado):
    r = logueado.get("/solicitud/nueva?efectivo=100.000&cuotas=6")
    assert r.status_code == 200
    assert "$125.509" in r.text and "Completá tus datos" in r.text


def test_simulacion_invalida_vuelve_al_simulador(logueado):
    r = logueado.get("/solicitud/nueva?efectivo=abc&cuotas=6", follow_redirects=False)
    assert r.headers["location"] == "/#simulador"


def test_post_sin_sesion_es_401(client, tarifas):
    assert client.post("/solicitud", data=FORM_OK, headers=ORIGEN).status_code == 401


def test_post_sin_csrf_es_403(logueado, db):
    datos = {**FORM_OK, "efectivo": "100000", "cuotas": "6"}
    assert logueado.post("/solicitud", data=datos, headers=ORIGEN).status_code == 403
    assert db.scalars(select(Solicitud)).first() is None


# ── Alta ──────────────────────────────────────────────────────────────────
def test_envio_ok(logueado, db):
    r = enviar(logueado, db)
    assert r.status_code == 303 and r.headers["location"] == "/mis-solicitudes?aviso=enviada"
    s = db.scalars(select(Solicitud)).one()
    assert s.estado == "enviada"
    assert s.efectivo == Decimal("100000") and s.total_tarjeta == Decimal("125509")
    assert s.comision_mp == Decimal("0.0440") and s.margen == Decimal("0.1500")
    assert s.tarifa_vigente_desde == date(2026, 11, 26)
    assert s.dni == "30123456" and s.cuil == "27301234568" and s.telefono == "+5491123456789"
    assert s.terminos_version and s.declaracion_titular is True and s.ip_origen
    assert s.alertas == []


def test_el_navegador_no_puede_cambiar_el_total(logueado, db):
    enviar(logueado, db, total_tarjeta="1", margen="0")
    assert db.scalars(select(Solicitud)).one().total_tarjeta == Decimal("125509")


def test_datos_personales_cifrados_en_la_base(logueado, db):
    enviar(logueado, db)
    from app.core.cifrado import descifrar
    columnas = ("nombre", "apellido", "dni", "cuil", "fecha_nacimiento", "telefono", "localidad", "cbu", "ip_origen")
    fila = db.execute(text(f"SELECT {', '.join(columnas)}, dni_hmac FROM solicitud")).one()
    esperado = ("Ana María", "Pérez", "30123456", "27301234568", "1984-03-10", "+5491123456789",
                "La Plata, Buenos Aires", "2850590940090418135201", "testclient")
    for columna, crudo, claro in zip(columnas, fila, esperado):
        assert crudo.startswith("gAAAAA"), columna          # token Fernet, no texto plano
        assert claro not in crudo, columna
        assert descifrar(crudo) == claro, columna
    assert len(fila.dni_hmac) == 64 and "30123456" not in fila.dni_hmac
    cuil_hmac = db.execute(text("SELECT cuil_hmac FROM solicitud")).scalar_one()
    assert len(cuil_hmac) == 64 and "27301234568" not in cuil_hmac


def test_errores_de_validacion_se_muestran(logueado, db):
    r = enviar(logueado, db, cuil="20123456786")
    assert r.status_code == 422
    assert "no corresponde al DNI" in r.text
    assert 'value="Ana María"' in r.text  # no pierde lo que ya escribió
    assert db.scalars(select(Solicitud)).first() is None


# ── F3: tope por cuenta ───────────────────────────────────────────────────
def test_tope_de_la_cuenta(logueado, db):
    """La cuenta de `logueado` se habilitó con una invitación de tope $300.000."""
    r = logueado.get("/solicitud/nueva?efectivo=500000&cuotas=6")
    assert "Tu monto máximo es $300.000" in r.text
    r = enviar(logueado, db, efectivo="500000")
    assert r.status_code == 409 and "Tu monto máximo es $300.000" in r.text
    assert db.scalars(select(Solicitud)).first() is None
    intento = db.scalars(select(IntentoRechazado)).one()
    assert intento.motivo == "supera_tope" and intento.cuil_hmac and intento.cbu_hmac
    assert enviar(logueado, db, efectivo="300000").status_code == 303


def test_ningun_texto_revela_si_un_dni_fue_cliente(logueado, db):
    for pagina in (logueado.get("/solicitud/nueva?efectivo=500000&cuotas=6").text, enviar(logueado, db, efectivo="500000").text):
        assert "primera solicitud" not in pagina and "ya sos cliente" not in pagina.lower()


def test_el_tope_lo_cambia_luna_y_vale_en_el_acto(logueado, db):
    usuario = usuario_de_la_sesion(db, logueado)
    usuario.tope_efectivo = Decimal("600000")
    db.commit()
    assert enviar(logueado, db, efectivo="500000").status_code == 303


def test_el_dni_de_un_buen_cliente_no_levanta_el_tope(client, db, tarifas):
    """Antes el tope era por DNI: con el DNI de un cliente con historial se podía pedir sin tope."""
    loguear(client, sub="buena-clienta")
    habilitar(db, client, tope="900000")
    enviar(client, db, efectivo="800000")
    db.execute(text("UPDATE solicitud SET estado='finalizada'"))
    db.commit()
    loguear(client, sub="cuenta-nueva", email="nueva@example.com")
    habilitar(db, client, tope="100000")
    r = enviar(client, db, efectivo="800000")  # mismo DNI y CUIL de FORM_OK
    assert r.status_code == 409 and "Tu monto máximo es $100.000" in r.text


def test_historial_finalizado_no_levanta_el_tope_de_la_cuenta(logueado, db):
    enviar(logueado, db)
    db.execute(text("UPDATE solicitud SET estado='finalizada'"))
    db.commit()
    assert enviar(logueado, db, efectivo="500000").status_code == 409


def test_aprobada_no_cuenta_como_historial():
    from app.models.solicitud import ESTADOS_CON_HISTORIAL
    assert ESTADOS_CON_HISTORIAL == ("finalizada",)


def test_aprobada_sigue_activa_y_finalizada_no(logueado, db):
    enviar(logueado, db)
    s = db.scalars(select(Solicitud)).one()
    s.estado = "aprobada"
    db.commit()
    assert enviar(logueado, db).status_code == 409
    s.estado = "finalizada"
    db.commit()
    assert enviar(logueado, db).status_code == 303


def test_una_solicitud_activa_por_usuario(logueado, db):
    assert enviar(logueado, db).status_code == 303
    r = enviar(logueado, db)
    assert r.status_code == 409 and "Ya tenés una solicitud en curso" in r.text
    assert logueado.get("/solicitud/nueva?efectivo=100000&cuotas=6", follow_redirects=False).headers["location"] \
        == "/mis-solicitudes?aviso=en_curso"


def test_una_solicitud_activa_por_dni_aunque_cambie_la_cuenta(client, db, tarifas):
    loguear(client)
    enviar(client, db)
    loguear(client, sub="otra-cuenta", email="otra@example.com")
    r = enviar(client, db)
    assert r.status_code == 409 and MENSAJE_GENERICO in r.text
    assert len(db.scalars(select(Solicitud)).all()) == 1


def test_indice_unico_frena_duplicados_concurrentes(logueado, db):
    """Aunque la verificación previa se saltee, la base no deja dos activas del mismo usuario."""
    from sqlalchemy.exc import IntegrityError
    enviar(logueado, db)
    original = db.scalars(select(Solicitud)).one()
    copia = {c.name: getattr(original, c.key) for c in Solicitud.__table__.columns if c.name != "id"}
    copia["dni_hmac"] = "x" * 64
    db.add(Solicitud(**copia))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_alertas_de_coincidencias(client, db, tarifas):
    loguear(client)
    enviar(client, db)
    primera = db.scalars(select(Solicitud)).one()
    primera.estado = "rechazada"
    db.commit()
    # Otra persona (otro DNI) usa el mismo CBU y el mismo teléfono desde otra cuenta
    loguear(client, sub="otra", email="otra@example.com")
    enviar(client, db, dni="12345678", cuil="20123456786")
    nueva = db.scalars(select(Solicitud).where(Solicitud.estado == "enviada")).one()
    tipos = {a["tipo"] for a in nueva.alertas}
    assert tipos == {"cbu_otro_dni", "telefono_otro_dni"}
    assert all(a["solicitud_relacionada"] == str(primera.id) for a in nueva.alertas)


def test_alerta_mismo_dni_desde_otra_cuenta(client, db, tarifas):
    loguear(client)
    enviar(client, db)
    db.execute(text("UPDATE solicitud SET estado='rechazada'"))
    db.commit()
    loguear(client, sub="otra", email="otra@example.com")
    enviar(client, db)
    nueva = db.scalars(select(Solicitud).where(Solicitud.estado == "enviada")).one()
    assert [a["tipo"] for a in nueva.alertas] == ["dni_otra_cuenta"]


# ── F1: DNI canónico / F2: una activa por CUIL ────────────────────────────
def test_dni_con_cero_adelante_no_saltea_la_unicidad(client, db, tarifas):
    """"01234567" y "1234567" son el mismo DNI: comparten dni_hmac y chocan."""
    loguear(client)
    assert enviar(client, db, dni="1234567", cuil="20012345675").status_code == 303
    loguear(client, sub="otra-cuenta", email="otra@example.com")
    r = enviar(client, db, dni="01234567", cuil="20012345675")
    assert r.status_code == 409
    assert len(db.scalars(select(Solicitud)).all()) == 1
    assert db.scalars(select(Solicitud)).one().dni == "1234567"


def test_alerta_dni_otra_cuenta_con_ceros_adelante(client, db, tarifas):
    loguear(client)
    enviar(client, db, dni="1234567", cuil="20012345675")
    db.execute(text("UPDATE solicitud SET estado='rechazada'"))
    db.commit()
    loguear(client, sub="otra", email="otra@example.com")
    enviar(client, db, dni="01.234.567", cuil="20012345675")
    nueva = db.scalars(select(Solicitud).where(Solicitud.estado == "enviada")).one()
    assert "dni_otra_cuenta" in {a["tipo"] for a in nueva.alertas}


def test_mismo_dni_con_otro_prefijo_de_cuil_tambien_choca(client, db, tarifas):
    """El índice por DNI se mantiene: 20-12345678-6 y 23-12345678-? son la misma persona."""
    from app.services.validaciones import cuil_valido
    otro = next(f"23{dni}{v}" for dni in ["12345678"] for v in range(10) if cuil_valido(f"23{dni}{v}"))
    loguear(client)
    enviar(client, db, dni="12345678", cuil="20123456786")
    loguear(client, sub="otra", email="otra@example.com")
    assert enviar(client, db, dni="12345678", cuil=otro).status_code == 409


def test_indice_unico_por_cuil(client, db, tarifas):
    """Aunque se salteen la verificación previa y los otros índices, la base no deja dos activas del mismo CUIL."""
    from sqlalchemy.exc import IntegrityError
    loguear(client)
    enviar(client, db)
    loguear(client, sub="otra", email="otra@example.com")
    otro_usuario = db.scalars(select(Usuario).where(Usuario.google_sub == "otra")).one()
    original = db.scalars(select(Solicitud)).one()
    copia = {c.key: getattr(original, c.key) for c in Solicitud.__table__.columns if c.name != "id"}
    copia.update(dni_hmac="x" * 64, usuario_id=otro_usuario.id)
    db.add(Solicitud(**copia))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    # Si la primera ya no está activa, el mismo CUIL puede volver a pedir.
    original.estado = "rechazada"
    db.commit()
    db.add(Solicitud(**copia))
    db.commit()


# ── F4/F5: respuesta uniforme e intento registrado ────────────────────────
def _segunda_cuenta_mismo_dni(client, db):
    loguear(client)
    enviar(client, db)
    primera = db.scalars(select(Solicitud)).one()
    loguear(client, sub="otra-cuenta", email="otra@example.com")
    return primera


def test_dni_con_solicitud_activa_de_otra_cuenta_da_mensaje_generico(client, db, tarifas):
    primera = _segunda_cuenta_mismo_dni(client, db)
    r = enviar(client, db)
    assert r.status_code == 409 and MENSAJE_GENERICO in r.text
    # Nada que revele que ese DNI ya tiene una solicitud.
    for texto in ("con ese DNI", "ya tiene", "en curso", "Si no la hiciste vos"):
        assert texto not in r.text
    intento = db.scalars(select(IntentoRechazado)).one()
    assert intento.motivo == "cuil_con_solicitud_activa" and intento.solicitud_existente_id == primera.id
    assert intento.usuario_id == usuario_de_la_sesion(db, client).id
    assert intento.cuil_hmac == primera.cuil_hmac and intento.cbu_hmac == primera.cbu_hmac


def test_pasarse_del_tope_no_revela_si_el_dni_tiene_una_activa(client, db, tarifas):
    """Revisión: con el tope antes que el DNI, un CUIL con solicitud activa y uno libre dan la misma respuesta."""
    primera = _segunda_cuenta_mismo_dni(client, db)
    con_activa = enviar(client, db, efectivo="900000")
    libre = enviar(client, db, efectivo="900000", dni="12345678", cuil="20123456786")
    assert con_activa.status_code == libre.status_code == 409
    assert "Tu monto máximo es $300.000" in con_activa.text and "Tu monto máximo es $300.000" in libre.text
    assert MENSAJE_GENERICO not in con_activa.text
    intentos = db.scalars(select(IntentoRechazado).order_by(IntentoRechazado.creado_en)).all()
    assert [i.motivo for i in intentos] == ["supera_tope", "supera_tope"]
    assert intentos[0].solicitud_existente_id == primera.id and intentos[1].solicitud_existente_id is None
    assert intentos[0].efectivo == Decimal("900000") and intentos[0].dni_hmac == primera.dni_hmac
    assert intentos[0].telefono_hmac == primera.telefono_hmac


def test_intento_rechazado_no_guarda_datos_en_claro(client, db, tarifas):
    _segunda_cuenta_mismo_dni(client, db)
    enviar(client, db)
    fila = " ".join(str(v) for v in db.execute(text("SELECT * FROM intento_rechazado")).one())
    for dato in ("30123456", "27301234568", "2850590940090418135201", "testclient"):
        assert dato not in fila


def test_la_propia_cuenta_si_ve_que_tiene_una_en_curso(logueado, db):
    enviar(logueado, db)
    r = enviar(logueado, db)
    assert r.status_code == 409 and MENSAJE_EN_CURSO in r.text and MENSAJE_GENERICO not in r.text


def test_carrera_contra_otra_cuenta_responde_igual_que_sin_carrera(client, db, tarifas, monkeypatch):
    """El chequeo previo no ve la otra solicitud (llegó al mismo tiempo): el índice frena el INSERT y la
    respuesta es la misma que sin carrera, con el intento registrado sobre la que ganó."""
    from app.services import solicitudes as servicio
    primera = _segunda_cuenta_mismo_dni(client, db)
    real = servicio.solicitud_activa_misma_persona
    llamadas = []

    def ciega_la_primera_vez(*args):
        llamadas.append(1)
        return None if len(llamadas) == 1 else real(*args)

    monkeypatch.setattr(servicio, "solicitud_activa_misma_persona", ciega_la_primera_vez)
    r = enviar(client, db)
    assert r.status_code == 409 and MENSAJE_GENERICO in r.text
    assert len(db.scalars(select(Solicitud)).all()) == 1
    assert db.scalars(select(IntentoRechazado)).one().solicitud_existente_id == primera.id


def test_carrera_de_la_misma_cuenta(logueado, db, monkeypatch):
    from app.services import solicitudes as servicio
    enviar(logueado, db)
    real = servicio.solicitud_activa_del_usuario
    llamadas = []

    def ciega_la_primera_vez(*args):
        llamadas.append(1)
        return None if len(llamadas) == 1 else real(*args)

    monkeypatch.setattr(servicio, "solicitud_activa_del_usuario", ciega_la_primera_vez)
    monkeypatch.setattr(servicio, "solicitud_activa_misma_persona", lambda *a: None)
    r = enviar(logueado, db)
    assert r.status_code == 409 and MENSAJE_EN_CURSO in r.text
    assert db.scalars(select(IntentoRechazado)).first() is None


# ── F7: user-agent limpio ─────────────────────────────────────────────────
def test_user_agent_se_guarda_sin_caracteres_de_control_ni_bidi(logueado, db):
    from app.services.simulador import simular
    from app.services.solicitudes import Evidencia, crear_solicitud
    from app.services.validaciones import validar_formulario
    from app.models import TarjetaTarifa
    usuario = usuario_de_la_sesion(db, logueado)
    tarifa = db.scalars(select(TarjetaTarifa).where(TarjetaTarifa.cuotas == 6)).one()
    datos, _ = validar_formulario(FORM_OK, date(2026, 11, 28))
    sim = simular(Decimal("100000"), 6, tarifa.comision_mp, tarifa.margen)
    ua = "Mozilla/5.0" + chr(0) + chr(0x202E) + " (X11)" + chr(10) + "Admin: ok" + chr(0x2066) + "x" * 400
    s = crear_solicitud(db, usuario, datos, sim, tarifa, Evidencia(ip="1.2.3.4", user_agent=ua))
    assert s.user_agent.startswith("Mozilla/5.0 (X11) Admin: ok")
    assert all(ord(c) >= 32 and c not in (chr(0x202E), chr(0x2066)) for c in s.user_agent)
    assert len(s.user_agent) == 300


# ── Mis solicitudes ───────────────────────────────────────────────────────
def test_mis_solicitudes_lista_y_detalle(logueado, db):
    enviar(logueado, db)
    r = logueado.get("/mis-solicitudes?aviso=enviada")
    assert "Recibimos tu solicitud" in r.text and "$100.000" in r.text and "Recibida" in r.text
    s = db.scalars(select(Solicitud)).one()
    d = logueado.get(f"/mis-solicitudes/{s.id}")
    assert d.status_code == 200 and "$125.509" in d.text and "terminada en 5201" in d.text
    assert "2850590940090418135201" not in d.text  # el CBU completo no se muestra
    assert "DNI ***3456" in d.text                  # F6: DNI enmascarado
    assert "30123456" not in d.text and "27301234568" not in d.text


def test_mis_solicitudes_sin_sesion_va_al_login(client):
    r = client.get("/mis-solicitudes", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/auth/login?siguiente=")


def test_no_se_ven_solicitudes_ajenas(client, db, tarifas):
    loguear(client)
    enviar(client, db)
    ajena = db.scalars(select(Solicitud)).one()
    loguear(client, sub="intruso", email="intruso@example.com")
    r = client.get(f"/mis-solicitudes/{ajena.id}", headers={"accept": "text/html"})
    assert r.status_code == 404 and "30123456" not in r.text
    assert "$100.000" not in client.get("/mis-solicitudes").text
    assert client.get("/mis-solicitudes/no-es-uuid").status_code == 404


# ── Límite de intentos ────────────────────────────────────────────────────
def test_limite_simulador(client, tarifas):
    for _ in range(60):
        assert client.get("/simular", params={"efectivo": "100000", "cuotas": "6"}).status_code == 200
    r = client.get("/simular", params={"efectivo": "100000", "cuotas": "6"})
    assert r.status_code == 429


def test_limite_login(client):
    for _ in range(20):
        client.get("/auth/login", follow_redirects=False)
    r = client.get("/auth/login", follow_redirects=False, headers={"accept": "text/html"})
    assert r.status_code == 429 and "Demasiados intentos" in r.text


def test_limite_envio_por_usuario(logueado, db):
    for _ in range(20):
        enviar(logueado, db, cuil="mal")
    assert enviar(logueado, db).status_code == 429


def test_pagina_terminos(client):
    r = client.get("/terminos")
    assert r.status_code == 200 and "Ley 25.326" in r.text and "BORRADOR" in r.text
