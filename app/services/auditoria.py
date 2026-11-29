"""
Registro de auditoría. `auditar()` agrega la fila a la sesión de la base sin hacer commit:
así la acción y su registro se guardan juntos o no se guarda ninguno.
"""
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria
from app.models.usuario import Usuario
from app.services.sesiones import ahora


def auditar(db: Session, actor: Usuario | None, accion: str, objeto_tipo: str | None = None,
            objeto_id: object | None = None, **detalle) -> Auditoria:
    """`detalle`: solo ids, montos, estados o nombres de campos. Nunca datos personales."""
    registro = Auditoria(
        creado_en=ahora(),
        actor_id=actor.id if actor is not None else None,
        accion=accion,
        objeto_tipo=objeto_tipo,
        objeto_id=None if objeto_id is None else str(objeto_id),
        detalle=detalle,
    )
    db.add(registro)
    return registro
