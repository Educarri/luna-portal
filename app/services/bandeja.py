"""
Bandeja del panel: los números del día, el próximo paso de cada solicitud y el contador del menú.
Solo lectura: nada de esto cambia estados ni audita (las vistas que muestran nombres auditan en la ruta).
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.intento import IntentoRechazado
from app.models.solicitud import Solicitud
from app.services import checklist as servicio_checklist
from app.services import configuracion
from app.services.alertas import Alerta, calcular, pendientes
from app.services.sesiones import ahora
from app.services.solicitudes import solicitudes_de_hoy

EN_REVISION = ("enviada", "en_revision")

# Texto corto de cada paso para "Próximo paso" (el título completo está en el detalle).
PASO_CORTO = {
    "alertas": "Revisar alertas",
    "bcra": "Consultar BCRA o ARCA",
    "llamada": "Llamar al cliente",
    "qr": "Generar el QR",
    "pago": "Confirmar el pago",
    "titular": "Confirmar el titular del CBU",
    "registro": "Registrar pago y comprobante",
}


@dataclass
class FilaBandeja:
    s: Solicitud
    alertas_pendientes: list[Alerta] = field(default_factory=list)
    proximo: str = ""

    @property
    def altas(self) -> int:
        return sum(1 for a in self.alertas_pendientes if a.severidad == "ALTA")

    @property
    def resumen_alertas(self) -> tuple[str, str] | None:
        """(texto, clase del chip) de la alerta más grave sin revisar, o None."""
        if not self.alertas_pendientes:
            return None
        if self.altas:
            return (f"{self.altas} alta" + ("s" if self.altas > 1 else ""), "alta")
        n = len(self.alertas_pendientes)
        sev = "media" if any(a.severidad == "MEDIA" for a in self.alertas_pendientes) else "info"
        return (f"{n} {'alerta' if n == 1 else 'alertas'}", sev)


def proximo_paso(db: Session, s: Solicitud, alertas_pendientes: list[Alerta] | None = None) -> str:
    if s.estado not in EN_REVISION and s.estado != "aprobada":
        return ""
    if alertas_pendientes is None:
        alertas_pendientes = pendientes(calcular(db, s))
    if alertas_pendientes:  # aprobar y finalizar las rechazan: primero hay que revisarlas
        return "Revisar alertas"
    if s.estado == "aprobada":
        hechos = servicio_checklist.marcados(db, s)
        for p in servicio_checklist.pasos_activos():
            if p.clave not in hechos:
                return PASO_CORTO.get(p.clave, p.titulo)
        return "Transferir y finalizar" if not servicio_checklist.checklist_completo() else "Finalizar"
    if s.estado in EN_REVISION:
        hechos = servicio_checklist.marcados(db, s)
        for p in servicio_checklist.pasos_activos():
            if p.antes_de_aprobar and p.clave not in hechos:
                return PASO_CORTO.get(p.clave, p.titulo)
        return "Aprobar o rechazar"
    return ""


def filas(db: Session, solicitudes: list[Solicitud]) -> list[FilaBandeja]:
    resultado = []
    for s in solicitudes:
        activa = s.estado in EN_REVISION or s.estado == "aprobada"
        al = pendientes(calcular(db, s)) if activa else []
        resultado.append(FilaBandeja(s=s, alertas_pendientes=al, proximo=proximo_paso(db, s, al)))
    return resultado


def hace(dt: datetime) -> str:
    """"hace 3 horas", "hace 2 días" (para la bandeja)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    segundos = max(0, (ahora() - dt).total_seconds())
    if segundos < 3600:
        minutos = max(1, int(segundos // 60))
        return f"{minutos} min"
    if segundos < 86400:
        horas = int(segundos // 3600)
        return f"{horas} {'hora' if horas == 1 else 'horas'}"
    dias = int(segundos // 86400)
    return f"{dias} {'día' if dias == 1 else 'días'}"


def pendientes_de_revisar(db: Session) -> int:
    """Contador del menú: solicitudes enviadas o en revisión."""
    return db.scalar(select(func.count()).select_from(Solicitud).where(Solicitud.estado.in_(EN_REVISION))) or 0


@dataclass
class Resumen:
    para_revisar: int
    mas_vieja: datetime | None
    altas_sin_revisar: int
    solicitudes_con_altas: int
    por_finalizar: int
    efectivo_por_finalizar: Decimal
    nuevas_hoy: int
    limite_diario: int
    intentos_semana: int


def resumen(db: Session, filas_activas: list[FilaBandeja]) -> Resumen:
    en_revision = [f for f in filas_activas if f.s.estado in EN_REVISION]
    aprobadas = [f for f in filas_activas if f.s.estado == "aprobada"]
    hace_una_semana = ahora() - timedelta(days=7)
    return Resumen(
        para_revisar=len(en_revision),
        mas_vieja=min((f.s.creada_en for f in en_revision), default=None),
        altas_sin_revisar=sum(f.altas for f in filas_activas),
        solicitudes_con_altas=sum(1 for f in filas_activas if f.altas),
        por_finalizar=len(aprobadas),
        efectivo_por_finalizar=sum((f.s.efectivo for f in aprobadas), Decimal(0)),
        nuevas_hoy=solicitudes_de_hoy(db),
        limite_diario=configuracion.valor(db, "limite_diario_solicitudes"),
        intentos_semana=db.scalar(select(func.count()).select_from(IntentoRechazado)
                                  .where(IntentoRechazado.creado_en >= hace_una_semana)) or 0,
    )
