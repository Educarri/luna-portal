"""Checklist de desembolso con orden forzado, aprobar y finalizar (paso 3c)."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.core.cifrado import cifrar
from app.core.config import ZONA_HORARIA
from app.models import Auditoria, ChecklistPaso, Solicitud
from app.services import alertas as servicio_alertas
from app.services.sesiones import ahora
from tests.ayudas import habilitar
from tests.test_admin import csrf_actual, loguear_admin
from tests.test_auth import loguear
from tests.test_solicitudes import enviar

ORIGEN = {"origin": "http://testserver"}
DATOS = {
    "bcra": {"nota": "Central de Deudores: situación 1, nombre coincide"},
    "pago": {"fondos_liberados": "si"},
    "titular": {"coincide": "si"},
    "registro": {"mp_pago_id": "1234567890", "comprobante": "OP-998877"},
}


def crear(client, db, efectivo="100000", tope="300000", sub="cliente", **cambios):
    client.cookies.clear()
    loguear(client, sub=sub, email=f"{sub}@example.com")
    habilitar(db, client, tope=tope)
    enviar(client, db, efectivo=efectivo, **cambios)
    client.cookies.clear()
    loguear_admin(client)
    return db.scalars(select(Solicitud).order_by(Solicitud.creada_en.desc())).first()


@pytest.fixture
def solicitud(client, db, tarifas):
    return crear(client, db)


def marcar(client, db, s, paso, **extra):
    ahora_local = datetime.now(ZONA_HORARIA).strftime("%Y-%m-%dT%H:%M")  # "recién acreditado"
    datos = {**({"acreditado_en": ahora_local} if paso == "pago" else {}), **DATOS.get(paso, {}), **extra,
             "csrf_token": csrf_actual(db, client)}
    return client.post(f"/admin/solicitudes/{s.id}/checklist/{paso}", headers=ORIGEN, data=datos)


def accion(client, db, s, que):
    return client.post(f"/admin/solicitudes/{s.id}/{que}", headers=ORIGEN, data={"csrf_token": csrf_actual(db, client)})


def hasta_aprobar(client, db, s):
    for paso in ("alertas", "bcra", "llamada"):
        assert marcar(client, db, s, paso).status_code == 200, paso
    assert accion(client, db, s, "aprobar").status_code == 200


def test_recorrido_completo(client, db, solicitud):
    assert "Checklist antes de desembolsar" in client.get(f"/admin/solicitudes/{solicitud.id}").text
    hasta_aprobar(client, db, solicitud)
    db.refresh(solicitud)
    assert solicitud.estado == "aprobada" and solicitud.aprobada_en is not None
    for paso in ("qr", "pago", "titular", "registro"):
        r = marcar(client, db, solicitud, paso)
        assert r.status_code == 200, (paso, r.text[-500:])
    r = accion(client, db, solicitud, "finalizar")
    assert r.status_code == 200 and "Solicitud finalizada" in r.text
    db.refresh(solicitud)
    assert solicitud.estado == "finalizada" and solicitud.cerrada_en is not None

    pasos = [a.detalle.get("paso") for a in db.scalars(select(Auditoria).where(Auditoria.accion == "checklist_paso")
                                                         .order_by(Auditoria.creado_en))]
    assert pasos == ["alertas", "bcra", "llamada", "qr", "pago", "titular", "registro"]
    acciones = {a.accion for a in db.scalars(select(Auditoria))}
    assert {"solicitud_aprobada", "solicitud_finalizada"} <= acciones
    crudo = db.execute(text("SELECT datos FROM checklist_paso WHERE paso='registro'")).scalar_one()
    assert crudo.startswith("gAAAAA") and "1234567890" not in crudo
    ficha = client.get(f"/admin/solicitudes/{solicitud.id}/ficha").text
    assert "1234567890" in ficha and "OP-998877" in ficha and "fondos liberados" in ficha

    client.cookies.clear()
    loguear(client, sub="cliente", email="cliente@example.com")
    assert "Finalizada" in client.get(f"/mis-solicitudes/{solicitud.id}").text


def test_orden_forzado(client, db, solicitud):
    r = marcar(client, db, solicitud, "llamada")
    assert r.status_code == 422 and "Antes hay que marcar el paso 1" in r.text
    marcar(client, db, solicitud, "alertas")
    assert marcar(client, db, solicitud, "llamada").status_code == 422  # falta 1b
    assert marcar(client, db, solicitud, "qr").status_code == 422      # todavía no está aprobada
    assert marcar(client, db, solicitud, "inventado").status_code == 422


def test_no_se_aprueba_sin_los_pasos_previos(client, db, solicitud):
    marcar(client, db, solicitud, "alertas")
    r = accion(client, db, solicitud, "aprobar")
    assert r.status_code == 422 and "faltan los pasos 1b, 2" in r.text
    db.refresh(solicitud)
    assert solicitud.estado != "aprobada"


def test_no_se_finaliza_sin_todos_los_pasos(client, db, solicitud):
    hasta_aprobar(client, db, solicitud)
    marcar(client, db, solicitud, "qr")
    r = accion(client, db, solicitud, "finalizar")
    assert r.status_code == 422 and "faltan los pasos 4, 5, 6" in r.text


def test_un_paso_no_se_marca_dos_veces(client, db, solicitud):
    marcar(client, db, solicitud, "alertas")
    assert marcar(client, db, solicitud, "alertas").status_code == 422
    assert len(db.scalars(select(ChecklistPaso)).all()) == 1


def test_paso_1_exige_las_alertas_revisadas(client, db, tarifas):
    crear(client, db, sub="primera")
    otra = crear(client, db, sub="segunda")  # mismo DNI: intento rechazado → alerta ALTA en la primera
    primera = db.scalars(select(Solicitud)).one()
    assert otra.id == primera.id
    r = marcar(client, db, primera, "alertas")
    assert r.status_code == 422 and "Quedan alertas sin revisar" in r.text
    clave = servicio_alertas.pendientes(servicio_alertas.calcular(db, primera))[0].clave
    client.post(f"/admin/solicitudes/{primera.id}/alertas", headers=ORIGEN,
                data={"clave": clave, "nota": "Llamé a la titular, el otro intento no fue ella", "csrf_token": csrf_actual(db, client)})
    assert marcar(client, db, primera, "alertas").status_code == 200


def test_alerta_nueva_despues_del_paso_1_frena_la_aprobacion(client, db, tarifas):
    s = crear(client, db, sub="primera")
    for paso in ("alertas", "bcra", "llamada"):
        marcar(client, db, s, paso)
    crear(client, db, sub="segunda")  # aparece una alerta ALTA nueva
    r = accion(client, db, s, "aprobar")
    assert r.status_code == 422 and "alerta nueva" in r.text


def test_pago_de_cliente_nuevo_exige_fondos_liberados(client, db, solicitud):
    hasta_aprobar(client, db, solicitud)
    marcar(client, db, solicitud, "qr")
    r = marcar(client, db, solicitud, "pago", fondos_liberados="")
    assert r.status_code == 422 and "fondos ya liberados" in r.text


@pytest.mark.parametrize("fecha", ["", "ayer", "2020-01-01T10:00",
                                   (datetime.now(ZONA_HORARIA) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")])
def test_fecha_de_acreditacion_valida(client, db, solicitud, fecha):
    hasta_aprobar(client, db, solicitud)
    marcar(client, db, solicitud, "qr")
    assert marcar(client, db, solicitud, "pago", acreditado_en=fecha).status_code == 422


def test_titular_distinto_no_se_transfiere(client, db, solicitud):
    hasta_aprobar(client, db, solicitud)
    marcar(client, db, solicitud, "qr")
    marcar(client, db, solicitud, "pago")
    r = marcar(client, db, solicitud, "titular", coincide="")
    assert r.status_code == 422 and "rechazá la solicitud" in r.text
    r = client.post(f"/admin/solicitudes/{solicitud.id}/rechazar", headers=ORIGEN,
                    data={"nota": "El CBU es de otra persona", "csrf_token": csrf_actual(db, client)})
    db.refresh(solicitud)
    assert solicitud.estado == "rechazada"


@pytest.mark.parametrize("campo,valor", [("mp_pago_id", "12a45"), ("mp_pago_id", "123"), ("comprobante", "<x>"),
                                          ("comprobante", "")])
def test_registro_valida_los_datos(client, db, solicitud, campo, valor):
    hasta_aprobar(client, db, solicitud)
    for paso in ("qr", "pago", "titular"):
        marcar(client, db, solicitud, paso)
    assert marcar(client, db, solicitud, "registro", **{campo: valor}).status_code == 422


def test_bcra_pide_nota(client, db, solicitud):
    marcar(client, db, solicitud, "alertas")
    assert marcar(client, db, solicitud, "bcra", nota="").status_code == 422


def test_monto_alto_tiene_espera_antes_del_titular(client, db, tarifas):
    s = crear(client, db, efectivo="400000", tope="500000")
    hasta_aprobar(client, db, s)
    marcar(client, db, s, "qr")
    marcar(client, db, s, "pago")
    r = marcar(client, db, s, "titular")
    assert r.status_code == 422 and "espera obligatoria" in r.text
    s.espera_desembolso_hasta = ahora() - timedelta(minutes=1)  # pasaron las 24 h
    db.commit()
    assert marcar(client, db, s, "titular").status_code == 200


def test_monto_igual_al_umbral_no_espera(client, db, tarifas):
    s = crear(client, db, efectivo="300000", tope="500000")
    hasta_aprobar(client, db, s)
    marcar(client, db, s, "qr")
    marcar(client, db, s, "pago")
    assert marcar(client, db, s, "titular").status_code == 200


def test_checklist_exige_admin(client, db, solicitud):
    client.cookies.clear()
    loguear(client, sub="cliente", email="cliente@example.com")
    assert marcar(client, db, solicitud, "alertas").status_code == 403
    assert accion(client, db, solicitud, "aprobar").status_code == 403


def test_datos_alterados_frenan_el_checklist(client, db, solicitud):
    hasta_aprobar(client, db, solicitud)
    db.execute(text("UPDATE solicitud SET cbu = :v"), {"v": cifrar("0000003100000000000001")})
    db.commit()
    db.expire_all()
    r = marcar(client, db, solicitud, "qr")
    assert r.status_code == 409 and "No transfieras dinero" in r.text
    assert db.scalars(select(ChecklistPaso).where(ChecklistPaso.paso == "qr")).first() is None



# ── Ajustes de la revisión del paso 3 ─────────────────────────────────────
def test_alerta_nueva_despues_de_aprobar_frena_la_transferencia(client, db, tarifas):
    """Fraude A1: entre aprobar y transferir pueden pasar días; una alerta nueva frena el paso 5, no solo el cierre."""
    s = crear(client, db, sub="primera")
    hasta_aprobar(client, db, s)
    marcar(client, db, s, "qr")
    marcar(client, db, s, "pago")
    crear(client, db, sub="segunda")  # otra cuenta intenta con el mismo DNI: alerta ALTA nueva
    r = marcar(client, db, s, "titular")
    assert r.status_code == 422 and "Quedan alertas sin revisar" in r.text


def test_alerta_nueva_tras_el_paso_4_exige_confirmar_fondos(client, db, tarifas):
    from app.services import checklist as servicio
    s = crear(client, db, sub="primera")
    hasta_aprobar(client, db, s)
    marcar(client, db, s, "qr")
    # Simula un cliente que ya fue cliente: el paso 4 se marcó sin fondos liberados.
    import json
    from app.models import ChecklistPaso
    from app.services.sesiones import ahora as ahora_
    db.add(ChecklistPaso(solicitud_id=s.id, paso="pago", marcado_por_id=s.usuario_id, marcado_en=ahora_(),
                         datos=json.dumps({"acreditado_en": "2026-01-01T00:00", "fondos_liberados": False})))
    db.commit()
    assert servicio.falta_confirmar_fondos(db, s)  # cliente nuevo: hay que confirmar los fondos
    r = marcar(client, db, s, "titular")
    assert r.status_code == 422 and "fondos ya liberados" in r.text
    assert marcar(client, db, s, "titular", fondos_liberados="si").status_code == 200


def test_el_mismo_id_de_pago_no_sirve_para_dos_solicitudes(client, db, tarifas):
    primera = crear(client, db, sub="a")
    hasta_aprobar(client, db, primera)
    for paso in ("qr", "pago", "titular", "registro"):
        assert marcar(client, db, primera, paso).status_code == 200, paso
    segunda = crear(client, db, sub="b", dni="12345678", cuil="20123456786", cbu="0170099220000067797370",
                    telefono="11 5555-6666")
    assert segunda.id != primera.id
    hasta_aprobar(client, db, segunda)
    for paso in ("qr", "pago", "titular"):
        assert marcar(client, db, segunda, paso).status_code == 200, paso
    r = marcar(client, db, segunda, "registro")  # mismo ID de pago de MP que la primera
    assert r.status_code == 422 and "ya está registrado en otra solicitud" in r.text


def test_la_espera_se_fija_al_aprobar(client, db, tarifas):
    from app.services import configuracion
    from tests.ayudas import admin_de_prueba
    s = crear(client, db, efectivo="400000", tope="500000")
    hasta_aprobar(client, db, s)
    db.refresh(s)
    hasta = s.espera_desembolso_hasta
    assert hasta is not None
    configuracion.guardar(db, admin_de_prueba(db), {**{c: str(p.defecto) for c, p in configuracion.PARAMETROS.items()},
                                                    "espera_monto_alto_horas": "0"})
    db.refresh(s)
    assert s.espera_desembolso_hasta == hasta  # bajar la espera no acorta la que ya corre
