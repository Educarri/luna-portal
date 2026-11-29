"""
Revisión de solicitudes en /admin: estados, verificación de integridad (S6) y lectura auditada.

Estados: enviada → en_revision (con la primera acción de Luna; ningún GET cambia estado) → aprobada → finalizada, o rechazada desde cualquier activo.
Aprobar y finalizar dependen del checklist de desembolso (app/services/checklist.py).
Toda acción se audita en el mismo commit que el cambio; la auditoría nunca lleva datos personales.
"""
import hmac
import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.cifrado import indice_ciego, mac_integridad
from app.models.solicitud import ESTADOS, ESTADOS_ACTIVOS, Solicitud
from app.models.usuario import Usuario
from app.services.auditoria import auditar
from app.services.sesiones import ahora
from app.services.validaciones import dni_desde_cuil, texto_libre_valido

LARGO_NOTA_REVISION = 1000


class AccionInvalida(ValueError):
    """La acción no se puede hacer en el estado actual. El mensaje se muestra a Luna."""


# ── S6: integridad de los datos para desembolsar ──────────────────────────
def _campos_firmados(s: Solicitud) -> list[str]:
    # Formas canónicas: el mismo dato da el mismo texto venga del ORM o de una lectura sin tipo (migraciones).
    def plata(valor) -> str:
        return f"{Decimal(str(valor)):.2f}" if valor is not None else ""

    def fraccion(valor) -> str:
        return f"{Decimal(str(valor)):.4f}"

    def ident(valor) -> str:
        return str(uuid.UUID(str(valor)))

    return [ident(s.id), ident(s.usuario_id), s.dni, s.cuil, s.cbu, s.telefono, s.nombre, s.apellido,
            s.fecha_nacimiento, s.localidad, plata(s.efectivo), plata(s.total_tarjeta), str(s.cuotas),
            fraccion(s.comision_mp), fraccion(s.margen), s.tarjeta_marca, s.tarjeta_ultimos4, plata(s.tope_al_enviar)]


def calcular_integridad(s: Solicitud) -> str:
    return mac_integridad("solicitud", _campos_firmados(s))


def campos_sin_integridad(s: Solicitud) -> list[str]:
    """Qué no pasa la verificación: cada dato contra su índice ciego, el DNI contra el CUIL y la fila entera contra
    su MAC (que incluye el id y los montos). Detecta que alguien con escritura en la base cambió un CBU, un teléfono
    o un monto, aunque copie el par valor + índice desde otra solicitud. Sin MAC (fila sin firmar) también falla."""
    esperados = {
        "dni": (indice_ciego("dni", s.dni), s.dni_hmac),
        "cuil": (indice_ciego("cuil", s.cuil), s.cuil_hmac),
        "cbu": (indice_ciego("cbu", s.cbu), s.cbu_hmac),
        "telefono": (indice_ciego("telefono", s.telefono), s.telefono_hmac),
    }
    malos = [campo for campo, (calculado, guardado) in esperados.items() if calculado != guardado]
    if s.dni != dni_desde_cuil(s.cuil):
        malos.append("dni_cuil")
    # La fila entera (con su id): frena copiar CBU + índice ciego desde otra solicitud, o cambiar un monto.
    if not s.integridad_mac or not hmac.compare_digest(s.integridad_mac, calcular_integridad(s)):
        malos.append("fila")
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
def registrar_lectura(db: Session, admin: Usuario, s: Solicitud, vista: str = "detalle",
                      relacionadas: list | None = None) -> None:
    """Ley 25.326: queda registro de cada vez que se miran los datos personales completos (y de qué otras
    solicitudes se mostraron datos en la misma pantalla). Un GET no cambia el estado."""
    auditar(db, admin, "solicitud_vista", "solicitud", s.id, vista=vista,
            **({"relacionadas": [str(r) for r in relacionadas]} if relacionadas else {}))
    db.commit()


def iniciar_revision(db: Session, admin: Usuario, s: Solicitud) -> None:
    """La primera acción de Luna sobre una solicitud enviada (marcar un paso, reconocer una alerta) la pasa a
    en_revision. Se llama desde los POST, nunca desde un GET."""
    if s.estado == "enviada":
        momento = ahora()
        s.estado, s.revision_iniciada_en, s.actualizada_en = "en_revision", momento, momento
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
