"""Alertas calculadas al mostrar (paso 3b): en las dos direcciones, con severidad y reconocimiento con nota."""
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from app.models import AlertaReconocida, Auditoria, Solicitud, Usuario
from app.services import alertas as servicio
from app.services.invitaciones import deshabilitar_cuenta, invitacion_de
from app.services.sesiones import ahora
from tests.ayudas import admin_de_prueba, habilitar, nueva_invitacion, rechazar_hace, usuario_de_la_sesion
from tests.test_admin import csrf_actual, loguear_admin
from tests.test_auth import loguear
from tests.test_solicitudes import enviar

ORIGEN = {"origin": "http://testserver"}
OTRA_PERSONA = {"dni": "12345678", "cuil": "20123456786"}


def cvu_valido(cuerpo: str = "000000310000000000000") -> str:
    """Arma un CVU (empieza con 000) con sus dos dígitos verificadores."""
    def dv(bloque, pesos):
        return str((10 - sum(int(d) * p for d, p in zip(bloque, pesos)) % 10) % 10)
    b1 = cuerpo[:7]
    b2 = cuerpo[8:21]
    return b1 + dv(b1, (7, 1, 3, 9, 7, 1, 3)) + b2 + dv(b2, (3, 9, 7, 1, 3, 9, 7, 1, 3, 9, 7, 1, 3))


def como(client, db, sub, **habilitacion):
    client.cookies.clear()
    loguear(client, sub=sub, email=f"{sub}@example.com")
    habilitar(db, client, **habilitacion)


def ultima(db):
    return db.scalars(select(Solicitud).order_by(Solicitud.creada_en.desc())).first()


def tipos(db, s):
    return {a.tipo: a.severidad for a in servicio.calcular(db, s)}


def cerrar(db, s, estado="rechazada"):
    if estado == "rechazada":
        rechazar_hace(db, solicitud=s)  # fuera de la espera después de un rechazo
    else:
        s.estado = estado
        db.commit()


# ── Reglas ────────────────────────────────────────────────────────────────
def test_cuenta_con_varios_dni_en_las_dos_direcciones(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    primera = ultima(db)
    cerrar(db, primera)
    enviar(client, db, **OTRA_PERSONA)
    segunda = ultima(db)
    assert tipos(db, segunda)["cuenta_varios_dni"] == "ALTA"
    assert tipos(db, primera)["cuenta_varios_dni"] == "ALTA"  # también en la anterior


def test_mismo_cbu_con_otro_dni(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    primera = ultima(db)
    cerrar(db, primera)
    como(client, db, "b")
    enviar(client, db, **OTRA_PERSONA)
    assert tipos(db, ultima(db))["cbu_otro_dni"] == "ALTA"
    assert tipos(db, primera)["cbu_otro_dni"] == "ALTA"


def test_mismo_dni_otro_cbu_es_alta_si_ya_fue_cliente(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    primera = ultima(db)
    cerrar(db, primera, "rechazada")
    enviar(client, db, cbu="0170099220000067797370")
    assert tipos(db, ultima(db))["mismo_dni_otro_cbu"] == "MEDIA"
    cerrar(db, primera, "finalizada")
    assert tipos(db, ultima(db))["mismo_dni_otro_cbu"] == "ALTA"


def test_mismo_dni_con_otro_nombre_muestra_los_dos(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    cerrar(db, ultima(db))
    como(client, db, "b", nombre="Carlos", apellido="Gómez")
    enviar(client, db, nombre="Carlos", apellido="Gómez")
    alerta = next(a for a in servicio.calcular(db, ultima(db)) if a.tipo == "mismo_dni_otro_nombre")
    assert alerta.nombres == ("Carlos Gómez", "Ana María Pérez")


def test_reintento_tras_rechazo_solo_en_la_posterior(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    primera = ultima(db)
    cerrar(db, primera)
    enviar(client, db)
    assert "reintento_tras_rechazo" in tipos(db, ultima(db))
    assert "reintento_tras_rechazo" not in tipos(db, primera)


def test_intento_con_el_dni_de_una_activa_alerta_sobre_la_existente(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    existente = ultima(db)
    como(client, db, "b")
    enviar(client, db)  # mismo DNI: mensaje genérico e intento registrado
    assert tipos(db, existente)["intento_dni_con_solicitud_activa"] == "ALTA"


def test_link_disputado_alerta_en_la_solicitud_de_quien_lo_gano(client, db, tarifas):
    from tests.test_invitaciones import entrar_desde_link
    inv, token = nueva_invitacion(db)
    entrar_desde_link(client, token, sub="gano", email="gano@example.com", db=db)
    enviar(client, db)
    client.cookies.clear()
    entrar_desde_link(client, token, sub="llego-tarde", email="tarde@example.com", db=db)
    assert tipos(db, ultima(db))["invitacion_disputada"] == "ALTA"


@pytest.mark.parametrize("en_invitacion,esperado", [
    (("Ana", "Pérez de Gómez"), None),          # apellido de casada: coincide
    (("Ana", "Gómez"), "INFO"),                 # solo el nombre
    (("Carlos", "Gómez"), "MEDIA"),             # nada en común
])
def test_nombre_distinto_al_de_la_invitacion(client, db, tarifas, en_invitacion, esperado):
    como(client, db, "a", nombre=en_invitacion[0], apellido=en_invitacion[1])
    enviar(client, db)
    assert tipos(db, ultima(db)).get("nombre_distinto_invitacion") == esperado


def test_exposicion_acumulada(client, db, tarifas):
    como(client, db, "a", tope="300000")
    enviar(client, db, efectivo="250000")
    cerrar(db, ultima(db), "finalizada")
    enviar(client, db, efectivo="100000")
    alerta = next(a for a in servicio.calcular(db, ultima(db)) if a.tipo == "exposicion_acumulada")
    assert alerta.severidad == "MEDIA" and "$350.000" in alerta.detalle


def test_exposicion_fuera_de_la_ventana_no_cuenta(client, db, tarifas):
    como(client, db, "a", tope="300000")
    enviar(client, db, efectivo="250000")
    vieja = ultima(db)
    vieja.estado = "finalizada"
    vieja.creada_en = ahora() - timedelta(days=200)
    db.commit()
    enviar(client, db, efectivo="100000")
    assert "exposicion_acumulada" not in tipos(db, ultima(db))


def test_cvu_de_billetera_en_cliente_nuevo(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db, cbu=cvu_valido())
    s = ultima(db)
    assert tipos(db, s)["cvu_billetera"] == "BAJA"
    assert servicio.entidad_cbu(s.cbu) == "Billetera virtual (CVU)"
    assert servicio.entidad_cbu("2850590940090418135201") == "Banco Macro"


def test_recomendante_con_problemas_y_recomendaciones_rapidas(client, db, tarifas):
    from tests.test_invitaciones import entrar_desde_link
    inv_r, token_r = nueva_invitacion(db, nombre="Rita")
    entrar_desde_link(client, token_r, sub="rita", email="rita@example.com", db=db)
    rita = usuario_de_la_sesion(db, client)
    for nombre in ("Uno", "Dos"):
        nueva_invitacion(db, nombre=nombre, recomendado="", recomendado_por_usuario_id=rita.id)
    _, token = nueva_invitacion(db, recomendado="", recomendado_por_usuario_id=rita.id)
    client.cookies.clear()
    entrar_desde_link(client, token, sub="recomendada", email="r@example.com", db=db)
    enviar(client, db)
    assert tipos(db, ultima(db))["recomendaciones_rapidas"] == "MEDIA"
    assert "recomendante_con_alertas" not in tipos(db, ultima(db))
    deshabilitar_cuenta(db, admin_de_prueba(db), inv_r, "Sospechosa")
    assert tipos(db, ultima(db))["recomendante_con_alertas"] == "MEDIA"


# ── Reconocimiento ────────────────────────────────────────────────────────
@pytest.fixture
def con_alerta_alta(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    existente = ultima(db)
    como(client, db, "b")
    enviar(client, db)
    client.cookies.clear()
    loguear_admin(client)
    return existente


def clave_de(db, s, tipo):
    return next(a.clave for a in servicio.calcular(db, s) if a.tipo == tipo)


def reconocer(client, db, s, clave, nota):
    return client.post(f"/admin/solicitudes/{s.id}/alertas", headers=ORIGEN,
                       data={"clave": clave, "nota": nota, "csrf_token": csrf_actual(db, client)})


def test_detalle_muestra_las_alertas(client, db, con_alerta_alta):
    r = client.get(f"/admin/solicitudes/{con_alerta_alta.id}")
    assert "Otra cuenta intentó pedir con el DNI/CUIL" in r.text and "1 sin revisar" in r.text
    assert "Banco Macro" in r.text


def test_alerta_alta_pide_justificacion(client, db, con_alerta_alta):
    clave = clave_de(db, con_alerta_alta, "intento_dni_con_solicitud_activa")
    assert reconocer(client, db, con_alerta_alta, clave, "ok").status_code == 422
    r = reconocer(client, db, con_alerta_alta, clave, "Llamé a la titular: no fue ella, es un intento ajeno")
    assert r.status_code == 200 and "Alerta ALTA reconocida" in r.text
    assert servicio.pendientes(servicio.calcular(db, con_alerta_alta)) == []
    fila = db.execute(text("SELECT nota FROM alerta_reconocida")).scalar_one()
    assert fila.startswith("gAAAAA")
    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "alerta_reconocida")).one()
    assert registro.detalle == {"tipo": "intento_dni_con_solicitud_activa", "severidad": "ALTA"}


def test_no_se_reconoce_dos_veces_ni_una_clave_inventada(client, db, con_alerta_alta):
    clave = clave_de(db, con_alerta_alta, "intento_dni_con_solicitud_activa")
    nota = "Revisado con la titular por teléfono, todo bien"
    reconocer(client, db, con_alerta_alta, clave, nota)
    assert reconocer(client, db, con_alerta_alta, clave, nota).status_code == 422
    assert reconocer(client, db, con_alerta_alta, "inventada:1", nota).status_code == 422
    assert len(db.scalars(select(AlertaReconocida)).all()) == 1


def test_un_intento_nuevo_es_otra_alerta_para_revisar(client, db, con_alerta_alta):
    clave = clave_de(db, con_alerta_alta, "intento_dni_con_solicitud_activa")
    reconocer(client, db, con_alerta_alta, clave, "Revisado con la titular por teléfono, todo bien")
    client.cookies.clear()
    como(client, db, "c")
    enviar(client, db)
    assert len(servicio.pendientes(servicio.calcular(db, con_alerta_alta))) == 1


def test_info_no_hace_falta_reconocerla(client, db, tarifas):
    como(client, db, "a", nombre="Ana", apellido="Gómez")
    enviar(client, db)
    alertas = servicio.calcular(db, ultima(db))
    assert [a.severidad for a in alertas] == ["INFO"] and servicio.pendientes(alertas) == []


def test_reconocer_exige_admin(client, db, con_alerta_alta):
    clave = clave_de(db, con_alerta_alta, "intento_dni_con_solicitud_activa")
    client.cookies.clear()
    loguear(client, sub="a", email="a@example.com")
    assert reconocer(client, db, con_alerta_alta, clave, "x" * 30).status_code == 403


# ── Vistas ────────────────────────────────────────────────────────────────
def test_vista_de_intentos(client, db, con_alerta_alta):
    r = client.get("/admin/intentos")
    assert "El DNI/CUIL ya tenía una solicitud activa de otra cuenta" in r.text and "b@example.com" in r.text
    assert "Ver la solicitud existente" in r.text
    assert "b@example.com" not in client.get("/admin/intentos?motivo=sin_invitacion").text


def test_vistas_exigen_admin(client, db):
    for ruta in ("/admin/intentos", f"/admin/recomendados/{'0' * 8}-0000-0000-0000-{'0' * 12}"):
        assert client.get(ruta, follow_redirects=False).headers["location"] == "/admin/login"


def test_arbol_de_recomendados(client, db, tarifas):
    from tests.test_invitaciones import entrar_desde_link
    _, token_a = nueva_invitacion(db, nombre="Abuela")
    entrar_desde_link(client, token_a, sub="abuela", email="abuela@example.com", db=db)
    abuela = usuario_de_la_sesion(db, client)
    _, token_b = nueva_invitacion(db, nombre="Hija", recomendado="", recomendado_por_usuario_id=abuela.id)
    client.cookies.clear()
    entrar_desde_link(client, token_b, sub="hija", email="hija@example.com", db=db)
    hija = usuario_de_la_sesion(db, client)
    nueva_invitacion(db, nombre="Nieta", recomendado="", recomendado_por_usuario_id=hija.id)
    client.cookies.clear()
    loguear_admin(client)
    r = client.get(f"/admin/recomendados/{abuela.id}")
    assert r.status_code == 200
    assert r.text.index("Hija Pérez") < r.text.index("Nieta Pérez")
    assert "hija@example.com" in r.text and "invitación pendiente" in r.text



# ── Ajustes de la revisión del paso 3 ─────────────────────────────────────
def test_intento_de_la_misma_cuenta_con_otro_dni_es_cuenta_varios_dni(client, db, tarifas):
    """Fraude A2: la cuenta prueba con un DNI ajeno (rechazado por tope) y después pide con el suyo."""
    como(client, db, "a")
    enviar(client, db, efectivo="900000", **OTRA_PERSONA)  # rechazado por tope: queda el intento
    enviar(client, db)
    assert tipos(db, ultima(db))["cuenta_varios_dni"] == "ALTA"


def test_intento_con_el_mismo_cbu_y_otro_dni_es_alta(client, db, tarifas):
    como(client, db, "a")
    enviar(client, db)
    como(client, db, "b")
    enviar(client, db, efectivo="900000", **OTRA_PERSONA)  # mismo CBU, otro DNI, rechazado por tope
    assert tipos(db, db.scalars(select(Solicitud)).one())["cbu_otro_dni"] == "ALTA"


def test_intento_por_espera_sobre_un_dni_activo_sigue_siendo_alta(client, db, tarifas):
    """Fraude A3: aunque el atacante esté en espera tras un rechazo, la titular recibe la alerta ALTA."""
    como(client, db, "titular")
    enviar(client, db)
    titular = ultima(db)
    como(client, db, "atacante")
    enviar(client, db, **OTRA_PERSONA)
    rechazar_hace(db, dias=1, solicitud=ultima(db))
    enviar(client, db)  # con el DNI de la titular: rechazado por la espera
    assert tipos(db, titular)["intento_dni_con_solicitud_activa"] == "ALTA"


def test_recomendaciones_rapidas_cambia_de_clave_si_crece(client, db, tarifas):
    from tests.test_invitaciones import entrar_desde_link
    _, token_r = nueva_invitacion(db, nombre="Rita")
    entrar_desde_link(client, token_r, sub="rita", email="rita@example.com", db=db)
    rita = usuario_de_la_sesion(db, client)
    for nombre in ("Uno", "Dos"):
        nueva_invitacion(db, nombre=nombre, recomendado="", recomendado_por_usuario_id=rita.id)
    _, token = nueva_invitacion(db, recomendado="", recomendado_por_usuario_id=rita.id)
    client.cookies.clear()
    entrar_desde_link(client, token, sub="recomendada", email="r@example.com", db=db)
    enviar(client, db)
    antes = next(a.clave for a in servicio.calcular(db, ultima(db)) if a.tipo == "recomendaciones_rapidas")
    nueva_invitacion(db, nombre="Cuatro", recomendado="", recomendado_por_usuario_id=rita.id)
    despues = next(a.clave for a in servicio.calcular(db, ultima(db)) if a.tipo == "recomendaciones_rapidas")
    assert antes != despues
