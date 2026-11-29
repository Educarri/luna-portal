"""Ayudas compartidas por los tests."""
from decimal import Decimal

from sqlalchemy import select

from app.core.config import COOKIE_SESION
from app.models import Sesion, Usuario
from app.services.invitaciones import DatosInvitacion, crear_invitacion, hash_token, usar_invitacion
from app.services.sesiones import _hash


def usuario_de_la_sesion(db, client) -> Usuario:
    token = client.cookies.get(COOKIE_SESION)
    return db.scalars(select(Sesion).where(Sesion.token_hash == _hash(token))).one().usuario


def admin_de_prueba(db) -> Usuario:
    admin = db.scalars(select(Usuario).where(Usuario.google_sub == "sub-luna")).first()
    if admin is None:
        admin = Usuario(google_sub="sub-luna", email="luna@example.com", nombre="Luna")
        db.add(admin)
        db.commit()
    return admin


def nueva_invitacion(db, nombre="Ana María", apellido="Pérez", tope="300000", recomendado="Marta, clienta", **extra):
    """Crea una invitación como lo haría Luna y devuelve (invitacion, token)."""
    datos = DatosInvitacion(nombre=nombre, apellido=apellido, recomendado_por_texto=recomendado,
                            recomendado_por_usuario_id=extra.get("recomendado_por_usuario_id"),
                            tope=Decimal(tope), nota=extra.get("nota", ""))
    return crear_invitacion(db, admin_de_prueba(db), datos)


def habilitar(db, client, **kwargs) -> Usuario:
    """Habilita la cuenta de la sesión actual con una invitación (si todavía no tiene)."""
    usuario = usuario_de_la_sesion(db, client)
    if usuario.tope_efectivo is None:
        _, token = nueva_invitacion(db, **kwargs)
        usar_invitacion(db, hash_token(token), usuario, "1.2.3.4")
        db.refresh(usuario)
    return usuario


def rechazar_hace(db, dias: int = 8, solicitud=None) -> None:
    """Marca como rechazada (hace `dias` días, fuera de la espera de 7 días) una solicitud o todas las activas."""
    from datetime import timedelta

    from app.models import Solicitud
    from app.services.sesiones import ahora
    filas = [solicitud] if solicitud is not None else db.scalars(
        select(Solicitud).where(Solicitud.estado.in_(("enviada", "en_revision", "aprobada")))).all()
    for fila in filas:
        fila.estado = "rechazada"
        fila.actualizada_en = ahora() - timedelta(days=dias)
    db.commit()
