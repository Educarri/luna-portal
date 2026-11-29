"""
Solicitud de adelanto (modalidad tarjeta vía Mercado Pago).

- Datos personales en columnas `TextoCifrado` (un SELECT directo no los muestra).
- `*_hmac`: índices ciegos para detectar duplicados sin guardar el dato en claro.
- Simulación "congelada" al enviar: efectivo, total y tarifa usada.
- Una sola solicitud activa por DNI, por CUIL y por usuario: índices únicos parciales (a prueba de envíos simultáneos).
  El de DNI se mantiene porque un mismo DNI puede tener CUIL con prefijos distintos (20/23/24/27).
"""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.cifrado import TextoCifrado
from app.db.session import Base
from app.models.usuario import Usuario

ESTADOS = {
    "enviada": "Recibida",
    "en_revision": "En revisión",
    "aprobada": "Aprobada",
    "rechazada": "No aprobada",
    "finalizada": "Finalizada",  # cobrada y desembolsada: cierra la solicitud
}
ESTADOS_ACTIVOS = ("enviada", "en_revision", "aprobada")
# Estados que cuentan como "ya fue cliente" (alertas de /admin). Una aprobada todavía no se cobró ni se
# desembolsó, así que no cuenta. El tope ya no depende de esto: es de la cuenta y lo fija Luna (piloto).
ESTADOS_CON_HISTORIAL = ("finalizada",)
_FILTRO_ACTIVAS = text("estado IN ('enviada', 'en_revision', 'aprobada')")


class Solicitud(Base):
    __tablename__ = "solicitud"
    __table_args__ = (
        Index("uq_solicitud_activa_dni", "dni_hmac", unique=True,
              postgresql_where=_FILTRO_ACTIVAS, sqlite_where=_FILTRO_ACTIVAS),
        Index("uq_solicitud_activa_cuil", "cuil_hmac", unique=True,
              postgresql_where=_FILTRO_ACTIVAS, sqlite_where=_FILTRO_ACTIVAS),
        Index("uq_solicitud_activa_usuario", "usuario_id", unique=True,
              postgresql_where=_FILTRO_ACTIVAS, sqlite_where=_FILTRO_ACTIVAS),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False, index=True)
    estado: Mapped[str] = mapped_column(String(20), nullable=False, default="enviada")
    creada_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actualizada_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revision_iniciada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    aprobada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cerrada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # rechazada o finalizada

    # ── Simulación al momento de enviar ────────────────────────────────────
    modalidad: Mapped[str] = mapped_column(String(20), nullable=False, default="tarjeta_mp")
    efectivo: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    cuotas: Mapped[int] = mapped_column(Integer, nullable=False)
    total_tarjeta: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    comision_mp: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    margen: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    tarifa_vigente_desde: Mapped[date] = mapped_column(Date, nullable=False)
    tope_al_enviar: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # tope de la cuenta en ese momento

    # ── Datos personales (cifrados) ────────────────────────────────────────
    nombre: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    apellido: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    dni: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    cuil: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    fecha_nacimiento: Mapped[str] = mapped_column(TextoCifrado, nullable=False)  # ISO yyyy-mm-dd
    telefono: Mapped[str] = mapped_column(TextoCifrado, nullable=False)          # +549XXXXXXXXXX
    localidad: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    cbu: Mapped[str] = mapped_column(TextoCifrado, nullable=False)

    dni_hmac: Mapped[str] = mapped_column(String(64), nullable=False, index=True)  # del DNI derivado del CUIL
    cuil_hmac: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    cbu_hmac: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    telefono_hmac: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # S6: HMAC de la fila (id, identidad, CBU, teléfono y montos). Ver app/services/revision.py.
    integridad_mac: Mapped[str | None] = mapped_column(String(64))
    # Paso 9: hasta cuándo hay que esperar para confirmar el titular (se fija al aprobar).
    espera_desembolso_hasta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # ── Tarjeta: nunca el número completo ──────────────────────────────────
    tarjeta_marca: Mapped[str] = mapped_column(String(20), nullable=False)
    tarjeta_ultimos4: Mapped[str] = mapped_column(String(4), nullable=False)

    # ── Evidencia (defensa ante contracargos) ──────────────────────────────
    declaracion_titular: Mapped[bool] = mapped_column(Boolean, nullable=False)
    terminos_version: Mapped[str] = mapped_column(String(40), nullable=False)
    terminos_aceptados_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ip_origen: Mapped[str] = mapped_column(TextoCifrado, nullable=False)
    user_agent: Mapped[str] = mapped_column(String(300), nullable=False, default="")

    # ── Antifraude / revisión ──────────────────────────────────────────────
    alertas: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    nota_revision: Mapped[str | None] = mapped_column(TextoCifrado)  # nota de Luna al rechazar (cifrada)

    usuario: Mapped[Usuario] = relationship()

    @property
    def estado_texto(self) -> str:
        return ESTADOS.get(self.estado, self.estado)

    @property
    def activa(self) -> bool:
        return self.estado in ESTADOS_ACTIVOS
