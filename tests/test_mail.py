"""Avisos por mail a Luna (paso 3e): solo el ID o la cantidad, nunca datos personales; un fallo no rompe nada."""
import pytest
from sqlalchemy import select

from app.core import config
from app.models import Solicitud
from app.services import configuracion, mail
from tests.ayudas import admin_de_prueba, habilitar
from tests.test_auth import loguear
from tests.test_solicitudes import enviar

DATOS_PERSONALES = ("30123456", "27301234568", "2850590940090418135201", "+5491123456789", "Ana", "Pérez",
                    "La Plata", "ana@example.com")


class SMTPFalso:
    enviados: list = []
    falla = False

    def __init__(self, host, puerto, timeout=None, context=None):
        self.host, self.puerto = host, puerto
        self.tls = self.login_hecho = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self, context=None):
        self.tls = True

    def login(self, usuario, clave):
        self.login_hecho = (usuario, clave)

    def send_message(self, mensaje):
        if SMTPFalso.falla:
            raise OSError("conexión rechazada")
        SMTPFalso.enviados.append((self, mensaje))


@pytest.fixture
def smtp(monkeypatch):
    SMTPFalso.enviados, SMTPFalso.falla = [], False
    monkeypatch.setattr(mail.smtplib, "SMTP", SMTPFalso)
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", SMTPFalso)
    for nombre, valor in {"SMTP_HOST": "smtp.example.com", "SMTP_PUERTO": 587, "SMTP_SSL": False,
                          "SMTP_USUARIO": "avisos@example.com", "SMTP_CLAVE": "clave-app",
                          "SMTP_REMITENTE": "avisos@example.com", "MAIL_AVISOS_PARA": "luna@example.com"}.items():
        monkeypatch.setattr(config, nombre, valor)
    return SMTPFalso


def texto(mensaje) -> str:
    return mensaje["Subject"] + mensaje.get_content()


def test_aviso_de_solicitud_nueva_sin_datos_personales(client, db, tarifas, smtp):
    loguear(client)
    habilitar(db, client)
    assert enviar(client, db).status_code == 303
    s = db.scalars(select(Solicitud)).one()
    assert len(smtp.enviados) == 1
    servidor, mensaje = smtp.enviados[0]
    assert mensaje["To"] == "luna@example.com" and servidor.tls and servidor.login_hecho == ("avisos@example.com", "clave-app")
    contenido = texto(mensaje)
    assert str(s.id) in contenido and f"/admin/solicitudes/{s.id}" in contenido
    for dato in DATOS_PERSONALES:
        assert dato not in contenido, dato


def test_un_rechazo_no_manda_aviso(client, db, tarifas, smtp):
    loguear(client)
    habilitar(db, client)
    enviar(client, db, efectivo="900000")  # supera el tope
    assert smtp.enviados == []


def test_si_el_mail_falla_la_solicitud_queda_igual(client, db, tarifas, smtp, caplog):
    smtp.falla = True
    loguear(client)
    habilitar(db, client)
    assert enviar(client, db).status_code == 303
    assert db.scalars(select(Solicitud)).one() is not None
    assert "no se pudo enviar el aviso (OSError)" in caplog.text
    for dato in DATOS_PERSONALES:
        assert dato not in caplog.text


def test_aviso_de_limite_diario_una_sola_vez(client, db, tarifas, smtp):
    configuracion.guardar(db, admin_de_prueba(db), {**{c: str(p.defecto) for c, p in configuracion.PARAMETROS.items()},
                                                    "limite_diario_solicitudes": "1"})
    loguear(client)
    habilitar(db, client)
    enviar(client, db)
    asuntos = [m["Subject"] for _, m in smtp.enviados]
    assert asuntos == ["Luna Servicios: entró una solicitud nueva",
                       "Luna Servicios: se alcanzó el límite diario de solicitudes"]
    assert "Hoy entraron 1 solicitudes" in smtp.enviados[1][1].get_content()
    loguear(client, sub="otra", email="otra@example.com")
    habilitar(db, client)
    enviar(client, db, dni="12345678", cuil="20123456786")  # rechazada por el límite: no hay más mails
    assert len(smtp.enviados) == 2


def test_sin_smtp_configurado_no_se_manda_nada(monkeypatch):
    monkeypatch.setattr(config, "SMTP_HOST", "")
    llamado = []
    monkeypatch.setattr(mail.smtplib, "SMTP", lambda *a, **k: llamado.append(1))
    assert mail.aviso_solicitud_nueva("x") is False and llamado == []


def test_ssl_directo(smtp, monkeypatch):
    monkeypatch.setattr(config, "SMTP_SSL", True)
    monkeypatch.setattr(config, "SMTP_PUERTO", 465)
    assert mail.aviso_solicitud_nueva("id-1") is True
    servidor, _ = smtp.enviados[0]
    assert servidor.puerto == 465 and servidor.tls is False
