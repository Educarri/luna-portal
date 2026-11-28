"""
Sesiones del lado del servidor.

- Token de 32 bytes aleatorios en la cookie; en la base solo su SHA-256.
- Vence por inactividad (SESION_INACTIVIDAD) y por tiempo absoluto (SESION_ABSOLUTA).
- Al iniciar sesión se crea siempre un token nuevo (evita fijación de sesión).
"""
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import (
    ADMIN_AUTH_MAX_EDAD,
    SESION_ABSOLUTA,
    SESION_ADMIN_ABSOLUTA,
    SESION_ADMIN_INACTIVIDAD,
    SESION_INACTIVIDAD,
)
from app.models.usuario import Sesion, Usuario


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(dt: datetime) -> datetime:
    # SQLite devuelve datetimes sin zona; todo se guarda en UTC.
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class SesionActiva:
    sesion: Sesion
    usuario: Usuario


def duracion_absoluta(es_admin: bool) -> timedelta:
    return SESION_ADMIN_ABSOLUTA if es_admin else SESION_ABSOLUTA


def crear_sesion(db: Session, usuario: Usuario, *, es_admin: bool = False, auth_time: datetime | None = None) -> str:
    """Crea una sesión y devuelve el token en claro (solo va a la cookie)."""
    token = secrets.token_urlsafe(32)
    momento = ahora()
    expira = momento + duracion_absoluta(es_admin)
    if es_admin and auth_time is not None:
        # Nunca más de 12 h desde la última vez que Luna puso la contraseña en Google.
        expira = min(expira, auth_time + ADMIN_AUTH_MAX_EDAD)
    db.add(Sesion(
        token_hash=_hash(token),
        csrf_token=secrets.token_urlsafe(32),
        usuario_id=usuario.id,
        creada_en=momento,
        ultimo_uso=momento,
        expira_en=expira,
        es_admin=es_admin,
        auth_time=auth_time,
    ))
    db.commit()
    return token


def obtener_sesion(db: Session, token: str | None) -> SesionActiva | None:
    if not token or len(token) > 100:
        return None
    sesion = db.scalars(select(Sesion).where(Sesion.token_hash == _hash(token))).first()
    if sesion is None or sesion.revocada:
        return None
    momento = ahora()
    inactividad = SESION_ADMIN_INACTIVIDAD if sesion.es_admin else SESION_INACTIVIDAD
    if momento >= _aware(sesion.expira_en) or momento - _aware(sesion.ultimo_uso) >= inactividad:
        sesion.revocada = True
        db.commit()
        return None
    sesion.ultimo_uso = momento
    db.commit()
    return SesionActiva(sesion=sesion, usuario=sesion.usuario)


def revocar_sesion(db: Session, token: str | None) -> None:
    if not token or len(token) > 100:
        return
    db.execute(update(Sesion).where(Sesion.token_hash == _hash(token)).values(revocada=True))
    db.commit()


def purgar_sesiones(db: Session, dias_gracia: int = 7) -> int:
    """Borra sesiones revocadas o vencidas hace más de `dias_gracia` días. Devuelve cuántas borró.
    Pensada para correr periódicamente (tarea programada del hosting)."""
    limite = ahora() - timedelta(days=dias_gracia)
    resultado = db.execute(
        delete(Sesion).where(or_(Sesion.revocada.is_(True), Sesion.expira_en < limite))
    )
    db.commit()
    return resultado.rowcount or 0


def csrf_valido(sesion: Sesion, recibido: str | None) -> bool:
    return bool(recibido) and hmac.compare_digest(sesion.csrf_token, recibido)
