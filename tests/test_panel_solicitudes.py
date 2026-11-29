"""/admin/solicitudes: lista, detalle con lectura auditada, integridad (S6), rechazo y ficha."""
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.core.cifrado import cifrar
from app.models import Auditoria, Solicitud
from tests.test_admin import csrf_actual, loguear_admin
from tests.test_auth import loguear
from tests.test_solicitudes import enviar

ORIGEN = {"origin": "http://testserver"}


@pytest.fixture
def solicitud(client, db, tarifas):
    """Una solicitud enviada por un cliente; después la sesión queda como admin."""
    loguear(client, sub="sub-cliente")
    enviar(client, db)
    client.cookies.clear()
    loguear_admin(client)
    return db.scalars(select(Solicitud)).one()


def acciones(db):
    return [a.accion for a in db.scalars(select(Auditoria).order_by(Auditoria.creado_en))]


def test_lista_y_detalle_exigen_admin(client, db, solicitud):
    client.cookies.clear()
    assert client.get("/admin/solicitudes", follow_redirects=False).headers["location"] == "/admin/login"
    loguear(client, sub="sub-cliente")
    assert client.get(f"/admin/solicitudes/{solicitud.id}", follow_redirects=False).headers["location"] == "/admin/login"
    r = client.post(f"/admin/solicitudes/{solicitud.id}/rechazar", headers=ORIGEN,
                    data={"nota": "x", "csrf_token": csrf_actual(db, client)})
    assert r.status_code == 403


def test_lista_por_estado(client, db, solicitud):
    activas = client.get("/admin/solicitudes").text
    assert "$100.000" in activas and str(solicitud.id) in activas
    assert str(solicitud.id) not in client.get("/admin/solicitudes?estado=rechazada").text
    assert client.get("/admin/solicitudes?estado=<script>").status_code == 200  # filtro inválido → activas


def test_detalle_muestra_todo_y_queda_auditado(client, db, solicitud):
    r = client.get(f"/admin/solicitudes/{solicitud.id}")
    assert r.status_code == 200
    for dato in ("30123456", "27301234568", "2850590940090418135201", "+5491123456789", "La Plata"):
        assert dato in r.text
    assert "Invitación para" in r.text and "Ana María Pérez" in r.text
    db.refresh(solicitud)
    assert solicitud.estado == "enviada"  # un GET no cambia el estado
    client.get(f"/admin/solicitudes/{solicitud.id}")
    assert acciones(db).count("solicitud_vista") == 2 and "solicitud_en_revision" not in acciones(db)
    vista = db.scalars(select(Auditoria).where(Auditoria.accion == "solicitud_vista")).first()
    assert vista.objeto_id == str(solicitud.id) and vista.detalle == {"vista": "detalle"}


@pytest.mark.parametrize("columna,valor", [
    ("cbu", "0000003100000000000001"),      # alguien con escritura en la base redirige el desembolso
    ("telefono", "+5491199999999"),
    ("dni", "99999999"),
])
def test_datos_alterados_en_la_base_fallan_cerrado(client, db, solicitud, columna, valor):
    db.execute(text(f"UPDATE solicitud SET {columna} = :v"), {"v": cifrar(valor)})
    db.commit()
    db.expire_all()
    r = client.get(f"/admin/solicitudes/{solicitud.id}", headers={"accept": "text/html"})
    assert r.status_code == 409 and "No transfieras dinero" in r.text and valor not in r.text
    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "integridad_fallida")).one()
    assert columna in registro.detalle["campos"]
    assert valor not in str(registro.detalle)


def test_rechazar_con_motivo(client, db, solicitud):
    r = client.post(f"/admin/solicitudes/{solicitud.id}/rechazar", headers=ORIGEN,
                    data={"nota": "No contestó la llamada", "csrf_token": csrf_actual(db, client)})
    assert r.status_code == 200 and "Solicitud rechazada" in r.text and "No contestó la llamada" in r.text
    db.refresh(solicitud)
    assert solicitud.estado == "rechazada" and solicitud.cerrada_en is not None
    crudo = db.execute(text("SELECT nota_revision FROM solicitud")).scalar_one()
    assert crudo.startswith("gAAAAA")  # la nota va cifrada
    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "solicitud_rechazada")).one()
    assert registro.detalle == {"estado_anterior": "enviada"}


@pytest.mark.parametrize("nota", ["", "  ", "=1+1"])
def test_rechazar_exige_motivo_valido(client, db, solicitud, nota):
    r = client.post(f"/admin/solicitudes/{solicitud.id}/rechazar", headers=ORIGEN,
                    data={"nota": nota, "csrf_token": csrf_actual(db, client)})
    assert r.status_code == 422
    db.refresh(solicitud)
    assert solicitud.estado == "enviada"


def test_no_se_rechaza_dos_veces(client, db, solicitud):
    datos = {"nota": "Motivo", "csrf_token": csrf_actual(db, client)}
    client.post(f"/admin/solicitudes/{solicitud.id}/rechazar", headers=ORIGEN, data=datos)
    assert client.post(f"/admin/solicitudes/{solicitud.id}/rechazar", headers=ORIGEN, data=datos).status_code == 422


def test_el_cliente_no_ve_el_motivo_del_rechazo(client, db, solicitud):
    client.post(f"/admin/solicitudes/{solicitud.id}/rechazar", headers=ORIGEN,
                data={"nota": "Sospecha de cuenta mula", "csrf_token": csrf_actual(db, client)})
    client.cookies.clear()
    loguear(client, sub="sub-cliente")
    pagina = client.get(f"/mis-solicitudes/{solicitud.id}").text
    assert "No aprobada" in pagina and "Sospecha" not in pagina


def test_ficha_solo_para_aprobadas(client, db, solicitud):
    assert client.get(f"/admin/solicitudes/{solicitud.id}/ficha", headers={"accept": "text/html"}).status_code == 409
    db.execute(text("UPDATE solicitud SET estado='aprobada'"))
    db.commit()
    db.expire_all()
    r = client.get(f"/admin/solicitudes/{solicitud.id}/ficha")
    assert r.status_code == 200 and "2850590940090418135201" in r.text and "Marta, clienta" in r.text
    assert db.scalars(select(Auditoria).where(Auditoria.detalle["vista"].as_string() == "ficha")).first() is not None


def test_la_solicitud_guarda_el_tope_al_enviar(solicitud):
    assert solicitud.tope_al_enviar == Decimal("300000")


def test_404(client, db, solicitud):
    for sid in ("no-es-uuid", "00000000-0000-0000-0000-000000000000"):
        assert client.get(f"/admin/solicitudes/{sid}", headers={"accept": "text/html"}).status_code == 404


def test_login_rechazado_al_panel_queda_auditado_sin_datos(client, db):
    loguear_admin(client, sub="sub-intruso")
    registro = db.scalars(select(Auditoria)).one()
    assert registro.accion == "admin_login_rechazado" and registro.actor_id is None
    assert registro.detalle == {"motivo": "fuera_de_allowlist"}



# ── Ajustes de la revisión del paso 3 ─────────────────────────────────────
def test_la_primera_accion_pasa_a_en_revision(client, db, solicitud):
    client.post(f"/admin/solicitudes/{solicitud.id}/checklist/alertas", headers=ORIGEN,
                data={"csrf_token": csrf_actual(db, client)})
    db.refresh(solicitud)
    assert solicitud.estado == "en_revision" and acciones(db).count("solicitud_en_revision") == 1


def test_cbu_copiado_de_otra_fila_con_su_indice_falla_cerrado(client, db, tarifas):
    """Seguridad: copiar el par (cbu, cbu_hmac) de una solicitud del atacante a la de la víctima no pasa S6."""
    from tests.ayudas import habilitar
    loguear(client, sub="victima", email="v@example.com")
    habilitar(db, client)
    enviar(client, db)
    victima = db.scalars(select(Solicitud)).one()
    client.cookies.clear()
    loguear(client, sub="atacante", email="x@example.com")
    habilitar(db, client)
    enviar(client, db, dni="12345678", cuil="20123456786", cbu="0170099220000067797370", telefono="11 5555-6666")
    atacante = db.scalars(select(Solicitud).where(Solicitud.id != victima.id)).one()
    db.execute(text("UPDATE solicitud SET cbu = :c, cbu_hmac = :h WHERE id = :id"),
               {"c": db.execute(text("SELECT cbu FROM solicitud WHERE id = :id"), {"id": atacante.id.hex}).scalar_one(),
                "h": atacante.cbu_hmac, "id": victima.id.hex})
    db.commit()
    db.expire_all()
    client.cookies.clear()
    loguear_admin(client)
    r = client.get(f"/admin/solicitudes/{victima.id}", headers={"accept": "text/html"})
    assert r.status_code == 409 and "0170099220000067797370" not in r.text
    registro = db.scalars(select(Auditoria).where(Auditoria.accion == "integridad_fallida")).one()
    assert registro.detalle["campos"] == ["fila"]


@pytest.mark.parametrize("columna,valor", [("efectivo", "900000"), ("total_tarjeta", "1"), ("cuotas", "12")])
def test_montos_alterados_fallan_cerrado(client, db, solicitud, columna, valor):
    db.execute(text(f"UPDATE solicitud SET {columna} = :v"), {"v": valor})
    db.commit()
    db.expire_all()
    assert client.get(f"/admin/solicitudes/{solicitud.id}", headers={"accept": "text/html"}).status_code == 409


@pytest.mark.parametrize("accion,datos", [("alertas", {"clave": "x", "nota": "y"}), ("rechazar", {"nota": "Adulterada"})])
def test_las_pantallas_de_los_post_tambien_pasan_por_s6(client, db, solicitud, accion, datos):
    db.execute(text("UPDATE solicitud SET cbu = :v"), {"v": cifrar("0000003100000000000001")})
    db.commit()
    db.expire_all()
    r = client.post(f"/admin/solicitudes/{solicitud.id}/{accion}", headers=ORIGEN,
                    data={**datos, "csrf_token": csrf_actual(db, client)})
    assert r.status_code == 409 and "0000003100000000000001" not in r.text
    if accion == "rechazar":  # rechazar una solicitud adulterada se puede (y corresponde)
        db.refresh(solicitud)
        assert solicitud.estado == "rechazada"


def test_lecturas_de_listas_quedan_auditadas(client, db, solicitud):
    client.get("/admin/intentos")
    client.get("/admin/invitaciones")
    vistas = [a.detalle.get("vista") for a in db.scalars(select(Auditoria).where(Auditoria.accion == "vista"))]
    assert {"intentos", "invitaciones"} <= set(vistas)


def test_sesion_del_panel_vencida_lleva_al_login_del_panel(client, db, solicitud):
    client.cookies.clear()
    r = client.post(f"/admin/solicitudes/{solicitud.id}/rechazar", headers={**ORIGEN, "accept": "text/html"},
                    data={"nota": "x"})
    assert r.status_code == 401 and 'href="/admin/login"' in r.text


def test_errores_sin_textos_en_ingles(client):
    r = client.get("/no-existe", headers={"accept": "text/html"})
    assert r.status_code == 404 and "No encontramos esa página" in r.text and "Not Found" not in r.text


def test_solicitud_cerrada_no_ofrece_reconocer_alertas(client, db, tarifas):
    from tests.ayudas import habilitar, rechazar_hace
    loguear(client, sub="uno", email="uno@example.com")
    habilitar(db, client)
    enviar(client, db)
    rechazar_hace(db)
    client.cookies.clear()
    loguear(client, sub="dos", email="dos@example.com")
    habilitar(db, client)
    enviar(client, db, dni="12345678", cuil="20123456786")  # mismo CBU que la rechazada: alerta ALTA en las dos
    cerrada = db.scalars(select(Solicitud).where(Solicitud.estado == "rechazada")).one()
    client.cookies.clear()
    loguear_admin(client)
    pagina = client.get(f"/admin/solicitudes/{cerrada.id}").text
    assert "El mismo CBU/CVU se usó con otro DNI" in pagina and "Marcar como revisada" not in pagina
