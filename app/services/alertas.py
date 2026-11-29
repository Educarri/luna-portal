"""
Alertas de una solicitud, calculadas al mostrarla (docs/plan-piloto-portal.md, sección 3).

- Se calculan siempre en el momento y en las dos direcciones: si B coincide con A, la alerta aparece en A y en B,
  aunque A se haya enviado antes. No rechazan nada: las revisa Luna, una por una, con nota.
- Cada alerta tiene una `clave` estable (tipo + lo que la dispara): si aparece algo nuevo (otro intento, otra
  solicitud), es otra clave y hay que reconocerla de nuevo.
- Severidad: ALTA (pide justificación), MEDIA, BAJA; INFO se muestra pero no hace falta reconocerla.
"""
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.intento import MOTIVOS_INTENTO, IntentoRechazado
from app.models.invitacion import Invitacion
from app.models.panel import AlertaReconocida
from app.models.solicitud import ESTADOS_ACTIVOS, Solicitud
from app.models.usuario import Usuario
from app.services.auditoria import auditar
from app.services.configuracion import valor as config
from app.services.invitaciones import invitacion_de
from app.services.sesiones import _aware, ahora
from app.services.simulador import formatear_pesos
from app.services.validaciones import comparar_nombres, texto_libre_valido

ORDEN = {"ALTA": 0, "MEDIA": 1, "BAJA": 2, "INFO": 3}
MINIMO_JUSTIFICACION_ALTA = 20
LARGO_NOTA = 500

# Códigos de entidad (primeros 3 dígitos del CBU). Lista parcial de los más comunes: verificar con el BCRA.
ENTIDADES = {
    "007": "Banco de Galicia", "011": "Banco de la Nación Argentina", "014": "Banco de la Provincia de Buenos Aires",
    "015": "ICBC", "017": "BBVA", "020": "Banco de la Provincia de Córdoba", "027": "Banco Supervielle",
    "029": "Banco Ciudad", "034": "Banco Patagonia", "044": "Banco Hipotecario", "072": "Banco Santander",
    "143": "Brubank", "150": "HSBC", "191": "Banco Credicoop", "285": "Banco Macro", "299": "Banco Comafi",
    "330": "Nuevo Banco de Santa Fe", "386": "Nuevo Banco de Entre Ríos",
}


def entidad_cbu(cbu: str) -> str:
    if cbu.startswith("000"):
        return "Billetera virtual (CVU)"
    return ENTIDADES.get(cbu[:3], f"Entidad {cbu[:3]} (no está en la lista)")


@dataclass
class Alerta:
    clave: str
    tipo: str
    severidad: str
    detalle: str
    relacionada_id: uuid.UUID | None = None
    nombres: tuple[str, str] | None = None   # para mostrar uno al lado del otro
    contra: str = "En la otra solicitud"     # cómo se llama el segundo nombre
    reconocida: AlertaReconocida | None = field(default=None)

    @property
    def requiere_reconocer(self) -> bool:
        return self.severidad != "INFO"


def _nombre(s) -> str:
    return f"{s.nombre} {s.apellido}"


def calcular(db: Session, s: Solicitud) -> list[Alerta]:
    alertas: dict[str, Alerta] = {}

    def agregar(tipo, severidad, detalle, relacionada=None, sufijo=None, nombres=None, contra="En la otra solicitud"):
        clave = f"{tipo}:{sufijo or (relacionada.id if relacionada is not None else '')}"
        if clave not in alertas:
            alertas[clave] = Alerta(clave, tipo, severidad, detalle,
                                    relacionada.id if isinstance(relacionada, Solicitud) else None, nombres,
                                    contra)

    otras = list(db.scalars(select(Solicitud).where(Solicitud.id != s.id, or_(
        Solicitud.dni_hmac == s.dni_hmac, Solicitud.cbu_hmac == s.cbu_hmac,
        Solicitud.telefono_hmac == s.telefono_hmac, Solicitud.usuario_id == s.usuario_id,
    ))))
    mismo_dni = [o for o in otras if o.dni_hmac == s.dni_hmac]
    ya_fue_cliente = any(o.estado == "finalizada" for o in mismo_dni)
    grave = "ALTA" if ya_fue_cliente else "MEDIA"

    # ── Coincidencias con otras solicitudes (en las dos direcciones) ──────
    for o in otras:
        if o.usuario_id == s.usuario_id and o.dni_hmac != s.dni_hmac:
            agregar("cuenta_varios_dni", "ALTA", "La misma cuenta de Google presentó otro DNI.", o)
        if o.dni_hmac == s.dni_hmac and o.usuario_id != s.usuario_id:
            agregar("dni_otra_cuenta", "MEDIA", "El mismo DNI se usó desde otra cuenta de Google.", o)
        if o.cbu_hmac == s.cbu_hmac and o.dni_hmac != s.dni_hmac:
            agregar("cbu_otro_dni", "ALTA", "El mismo CBU/CVU se usó con otro DNI (posible cuenta de terceros).", o)
        if o.telefono_hmac == s.telefono_hmac and o.dni_hmac != s.dni_hmac:
            agregar("telefono_otro_dni", "MEDIA", "El mismo teléfono se usó con otro DNI.", o)
        if o.dni_hmac == s.dni_hmac:
            if o.cbu_hmac != s.cbu_hmac:
                agregar("mismo_dni_otro_cbu", grave, "El mismo DNI usó otro CBU/CVU.", o)
            if o.telefono_hmac != s.telefono_hmac:
                agregar("mismo_dni_otro_telefono", grave, "El mismo DNI usó otro teléfono.", o)
            if comparar_nombres(s.nombre, s.apellido, o.nombre, o.apellido) != "igual":
                agregar("mismo_dni_otro_nombre", grave, "El mismo DNI se presentó con otro nombre.", o,
                        nombres=(_nombre(s), _nombre(o)))
        if o.estado == "rechazada" and _aware(o.creada_en) < _aware(s.creada_en) and (
                o.dni_hmac == s.dni_hmac or o.usuario_id == s.usuario_id):
            agregar("reintento_tras_rechazo", "MEDIA", "La misma persona o cuenta ya tuvo una solicitud rechazada.", o)

    # ── Intentos rechazados que apuntan a esta solicitud o a esta persona ─
    intentos = db.scalars(select(IntentoRechazado).where(or_(
        IntentoRechazado.solicitud_existente_id == s.id,
        and_(IntentoRechazado.dni_hmac == s.dni_hmac, IntentoRechazado.usuario_id != s.usuario_id),
        and_(IntentoRechazado.usuario_id == s.usuario_id, IntentoRechazado.dni_hmac != s.dni_hmac),
        and_(IntentoRechazado.cbu_hmac == s.cbu_hmac, IntentoRechazado.dni_hmac != s.dni_hmac),
        and_(IntentoRechazado.telefono_hmac == s.telefono_hmac, IntentoRechazado.dni_hmac != s.dni_hmac),
    )))
    for i in intentos:
        # Un intento rechazado pesa lo mismo que la coincidencia equivalente entre solicitudes.
        if i.solicitud_existente_id == s.id or (
                i.motivo == "cuil_con_solicitud_activa" and i.dni_hmac == s.dni_hmac and i.usuario_id != s.usuario_id):
            agregar("intento_dni_con_solicitud_activa", "ALTA",
                    "Otra cuenta intentó pedir con el DNI/CUIL de esta solicitud. Llamá a la titular.", sufijo=i.id)
        elif i.usuario_id == s.usuario_id and i.dni_hmac and i.dni_hmac != s.dni_hmac:
            agregar("cuenta_varios_dni", "ALTA", "La misma cuenta intentó pedir con otro DNI (intento rechazado).",
                    sufijo=f"intento-{i.id}")
        elif i.cbu_hmac == s.cbu_hmac and i.dni_hmac and i.dni_hmac != s.dni_hmac:
            agregar("cbu_otro_dni", "ALTA", "El mismo CBU/CVU se intentó usar con otro DNI (intento rechazado).",
                    sufijo=f"intento-{i.id}")
        elif i.telefono_hmac == s.telefono_hmac and i.dni_hmac and i.dni_hmac != s.dni_hmac:
            agregar("telefono_otro_dni", "MEDIA", "El mismo teléfono se intentó usar con otro DNI (intento rechazado).",
                    sufijo=f"intento-{i.id}")
        else:
            agregar("intento_relacionado", "MEDIA",
                    f"Intento rechazado con datos de esta persona: {MOTIVOS_INTENTO.get(i.motivo, i.motivo)}.",
                    sufijo=i.id)

    # ── Invitación de la cuenta ────────────────────────────────────────────
    inv = invitacion_de(db, s.usuario)
    if inv is not None:
        resultado = comparar_nombres(s.nombre, s.apellido, inv.nombre, inv.apellido)
        if resultado != "igual":
            agregar("nombre_distinto_invitacion", "MEDIA" if resultado == "distinto" else "INFO",
                    "El nombre no coincide con el de la invitación." if resultado == "distinto"
                    else "El nombre coincide solo en parte con el de la invitación.",
                    sufijo="", nombres=(_nombre(s), _nombre(inv)), contra="En la invitación")
        for i in db.scalars(select(IntentoRechazado).where(
                IntentoRechazado.invitacion_id == inv.id, IntentoRechazado.motivo == "invitacion_reuso")):
            agregar("invitacion_disputada", "ALTA",
                    "Otra cuenta intentó usar el mismo link de invitación (¿link reenviado o robado?).", sufijo=i.id)
        _alertas_de_recomendacion(db, inv, agregar)

    # ── Exposición acumulada (fraude B1) ───────────────────────────────────
    tope = s.tope_al_enviar or s.usuario.tope_efectivo
    if tope:
        desde = _aware(s.creada_en) - timedelta(days=config(db, "ventana_exposicion_dias"))
        suma = s.efectivo + sum(
            (o.efectivo for o in otras
             if (o.dni_hmac == s.dni_hmac or o.usuario_id == s.usuario_id)
             and (o.estado in ESTADOS_ACTIVOS or (o.estado == "finalizada" and _aware(o.creada_en) >= desde))),
            Decimal(0))
        if suma > tope:
            agregar("exposicion_acumulada", "MEDIA",
                    f"Con esta solicitud, la persona suma ${formatear_pesos(suma)} entre lo activo y lo finalizado "
                    f"en la ventana: supera el tope de ${formatear_pesos(tope)}.",
                    sufijo=f"{int(suma // tope)}x")  # si sigue creciendo, es otra alerta para revisar

    if s.cbu.startswith("000") and not ya_fue_cliente:
        agregar("cvu_billetera", "BAJA", "CVU de billetera virtual en un cliente nuevo.", sufijo="")

    lista = sorted(alertas.values(), key=lambda a: (ORDEN[a.severidad], a.tipo))
    reconocidas = {r.clave: r for r in db.scalars(select(AlertaReconocida).where(AlertaReconocida.solicitud_id == s.id))}
    for a in lista:
        a.reconocida = reconocidas.get(a.clave)
    return lista


def _alertas_de_recomendacion(db: Session, inv: Invitacion, agregar) -> None:
    if inv.recomendado_por_usuario_id is None:
        return
    recomendante = db.get(Usuario, inv.recomendado_por_usuario_id)
    rechazadas = db.scalars(select(Solicitud.id).where(
        Solicitud.usuario_id == inv.recomendado_por_usuario_id, Solicitud.estado == "rechazada").limit(1)).first()
    if recomendante is not None and (recomendante.deshabilitada_en is not None or rechazadas is not None):
        agregar("recomendante_con_alertas", "MEDIA",
                "Quien lo recomendó tiene la cuenta deshabilitada o una solicitud rechazada.", sufijo="")
    ventana = timedelta(days=30)
    hermanas = [i for i in db.scalars(select(Invitacion).where(
        Invitacion.recomendado_por_usuario_id == inv.recomendado_por_usuario_id))
        if abs(_aware(i.creada_en) - _aware(inv.creada_en)) <= ventana]
    if len(hermanas) >= 3:
        agregar("recomendaciones_rapidas", "MEDIA",
                f"Quien lo recomendó trajo {len(hermanas)} invitaciones en 30 días.", sufijo=str(len(hermanas)))


def pendientes(alertas: list[Alerta]) -> list[Alerta]:
    return [a for a in alertas if a.requiere_reconocer and a.reconocida is None]


class ReconocimientoInvalido(ValueError):
    """El mensaje se muestra a Luna."""


def reconocer(db: Session, admin: Usuario, s: Solicitud, clave: str, texto_nota: str) -> Alerta:
    alerta = next((a for a in calcular(db, s) if a.clave == clave[:120]), None)
    if alerta is None:
        raise ReconocimientoInvalido("Esa alerta ya no aplica a esta solicitud. Recargá la página.")
    if alerta.reconocida is not None:
        raise ReconocimientoInvalido("Esa alerta ya está reconocida.")
    nota = texto_libre_valido(texto_nota, LARGO_NOTA)
    if not nota:
        raise ReconocimientoInvalido("Escribí qué revisaste (la nota queda registrada).")
    if alerta.severidad == "ALTA" and len(nota) < MINIMO_JUSTIFICACION_ALTA:
        raise ReconocimientoInvalido(
            f"Las alertas ALTAS piden una justificación de al menos {MINIMO_JUSTIFICACION_ALTA} caracteres.")
    db.add(AlertaReconocida(solicitud_id=s.id, clave=alerta.clave, severidad=alerta.severidad, nota=nota,
                            reconocida_por_id=admin.id, reconocida_en=ahora()))
    auditar(db, admin, "alerta_reconocida", "solicitud", s.id, tipo=alerta.tipo, severidad=alerta.severidad)
    try:
        db.commit()
    except IntegrityError:  # doble envío del mismo formulario
        db.rollback()
        raise ReconocimientoInvalido("Esa alerta ya está reconocida.") from None
    return alerta
