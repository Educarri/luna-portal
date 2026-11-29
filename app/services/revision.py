"""
Revisión de solicitudes en /admin: estados, verificación de integridad (S6) y lectura auditada.

Estados: enviada → en_revision (al abrirla Luna) → aprobada → finalizada, o rechazada desde cualquier activo.
Aprobar y finalizar dependen del checklist de desembolso (app/services/checklist.py).
Toda acción se audita en el mismo commit que el cambio; la auditoría nunca lleva datos personales.
"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.cifrado import indice_ciego
from app.models.solicitud import ESTADOS, ESTADOS_ACTIVOS, Solicitud
from app.models.usuario import Usuario
from app.services.auditoria import auditar
from app.services.sesiones import ahora
from app.services.validaciones import dni_desde_cuil, texto_libre_valido

LARGO_NOTA_REVISION = 1000


class AccionInvalida(ValueError):
    """La acción no se puede hacer en el estado actual. El mensaje se muestra a Luna."""


# ── S6: integridad de los datos para desembolsar ──────────────────────────
def campos_sin_integridad(s: Solicitud) -> list[str]:
    """Campos cuyo valor descifrado no coincide con su índice ciego. Si alguien con escritura en la base cambió
    un CBU o un teléfono (para redirigir un desembolso), el índice no coincide y esto lo detecta."""
    esperados = {
        "dni": (indice_ciego("dni", s.dni), s.dni_hmac),
        "cuil": (indice_ciego("cuil", s.cuil), s.cuil_hmac),
        "cbu": (indice_ciego("cbu", s.cbu), s.cbu_hmac),
        "telefono": (indice_ciego("telefono", s.telefono), s.telefono_hmac),
    }
    malos = [campo for campo, (calculado, guardado) in esperados.items() if calculado != guardado]
    if s.dni != dni_desde_cuil(s.cuil):
        malos.append("dni_cuil")
    return malos


# ── Lista ─────────────────────────────────────────────────────────────────
def listar(db: Session, estado: str | None = None, limite: int = 200) -> list[Solicitud]:
    consulta = select(Solicitud).order_by(Solicitud.creada_en.desc()).limit(limite)
    if estado in ESTADOS:
        consulta = consulta.where(Solicitud.estado == estado)
    elif estado == "activas":
        consulta = consulta.where(Solicitud.estado.in_(ESTADOS_ACTIVOS))
    return list(db.scalars(consulta))


def cantidades_por_estado(db: Session) -> dict[str, int]:
    return dict(db.execute(select(Solicitud.estado, func.count()).group_by(Solicitud.estado)).all())


# ── Acciones ──────────────────────────────────────────────────────────────
def registrar_lectura(db: Session, admin: Usuario, s: Solicitud, vista: str = "detalle") -> None:
    """Ley 25.326: queda registro de cada vez que se miran los datos personales completos."""
    auditar(db, admin, "solicitud_vista", "solicitud", s.id, vista=vista)
    if s.estado == "enviada":
        momento = ahora()
        s.estado = "en_revision"
        s.revision_iniciada_en = momento
        s.actualizada_en = momento
        auditar(db, admin, "solicitud_en_revision", "solicitud", s.id)
    db.commit()


def rechazar(db: Session, admin: Usuario, s: Solicitud, texto_nota: str) -> None:
    if s.estado not in ESTADOS_ACTIVOS:
        raise AccionInvalida("Solo se rechaza una solicitud activa.")
    nota = texto_libre_valido(texto_nota, LARGO_NOTA_REVISION)
    if not nota:
        raise AccionInvalida("Escribí el motivo del rechazo (queda registrado; el cliente no lo ve).")
    anterior = s.estado
    momento = ahora()
    s.estado = "rechazada"
    s.nota_revision = nota
    s.cerrada_en = momento
    s.actualizada_en = momento
    auditar(db, admin, "solicitud_rechazada", "solicitud", s.id, estado_anterior=anterior)
    db.commit()
