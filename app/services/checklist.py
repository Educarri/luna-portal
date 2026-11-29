"""
Checklist de desembolso (docs/riesgos-modalidad-tarjeta.md), con orden forzado.

Antes de aprobar: 1 alertas revisadas · 1b BCRA/ARCA · 2 llamada.
Después de aprobar: 3 QR · 4 pago acreditado (BLOQUEANTE) · 5 titular del CBU = CUIL (BLOQUEANTE) · 6 ID de pago
de MP y comprobante. "Finalizada" solo con todos los pasos y sin alertas sin revisar.
- Paso 7 (fondos liberados para clientes nuevos o con alertas) se exige dentro del paso 4.
- Paso 8 (nunca cambiar CBU ni teléfono) es una regla: la solicitud no tiene forma de editarse.
- Paso 9 (espera para montos altos) se exige antes del paso 5.
Un paso marcado no se desmarca: si algo salió mal, se rechaza la solicitud (todo queda auditado).

Con CHECKLIST_DESEMBOLSO="simple" (por defecto) solo se usan los pasos antes de aprobar: el cobro y la transferencia
siguen por fuera del portal y "finalizada" se marca cuando Luna terminó. Los pasos 3 a 6 quedan definidos acá.
"""
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.cifrado import indice_ciego
from app.core.config import ZONA_HORARIA
from app.models.panel import ChecklistPaso
from app.models.solicitud import Solicitud
from app.models.usuario import Usuario
from app.services.alertas import calcular, pendientes
from app.services.auditoria import auditar
from app.services.configuracion import umbral_monto_alto, valor as config
from app.services.revision import AccionInvalida
from app.services.sesiones import _aware, ahora
from app.services.validaciones import texto_libre_valido

LARGO_NOTA = 500
_RE_PAGO_MP = re.compile(r"[0-9]{6,20}")
_RE_COMPROBANTE = re.compile(r"[A-Za-z0-9-]{4,40}")


@dataclass(frozen=True)
class Paso:
    clave: str
    numero: str
    titulo: str
    antes_de_aprobar: bool
    bloqueante: bool = False


PASOS = (
    Paso("alertas", "1", "Revisé las alertas, una por una", True),
    Paso("bcra", "1b", "Consulté el CUIL en la Central de Deudores del BCRA o en la constancia de ARCA, "
                       "y el nombre coincide con el declarado", True),
    Paso("llamada", "2", "Llamé yo al teléfono declarado y confirmé nombre, monto, cuotas y que paga con SU tarjeta. "
                         "Pregunté si alguien le pidió que lo haga o lo está ayudando", True),
    Paso("qr", "3", "Generé el QR por el monto exacto, con el ID de la solicitud como referencia", False),
    Paso("pago", "4", "El pago está ACREDITADO (no solo aprobado). Comparé marca, últimos 4 y nombre del pagador "
                      "si Mercado Pago los muestra", False, bloqueante=True),
    Paso("titular", "5", "Al cargar la transferencia, el titular y el CUIT del destino coinciden con el CUIL de la "
                         "solicitud", False, bloqueante=True),
    Paso("registro", "6", "Registré el ID de pago de Mercado Pago y el comprobante de la transferencia", False),
)


def checklist_completo() -> bool:
    from app.core import config  # se lee en cada llamada: los tests pueden cambiar el modo
    return config.CHECKLIST_DESEMBOLSO == "completo"


def pasos_activos() -> tuple[Paso, ...]:
    """Modo "simple": solo los pasos antes de aprobar. Los demás siguen definidos, pero no se usan ni se muestran."""
    return PASOS if checklist_completo() else tuple(p for p in PASOS if p.antes_de_aprobar)


def por_clave() -> dict[str, Paso]:
    return {p.clave: p for p in pasos_activos()}


def marcados(db: Session, s: Solicitud) -> dict[str, ChecklistPaso]:
    return {p.paso: p for p in db.scalars(select(ChecklistPaso).where(ChecklistPaso.solicitud_id == s.id))}


def ya_fue_cliente(db: Session, s: Solicitud) -> bool:
    return db.scalars(select(Solicitud.id).where(
        Solicitud.dni_hmac == s.dni_hmac, Solicitud.estado == "finalizada", Solicitud.id != s.id).limit(1)).first() \
        is not None


def exige_fondos_liberados(db: Session, s: Solicitud) -> bool:
    """Paso 7: clientes nuevos o con alertas → transferir siempre con los fondos liberados."""
    return not ya_fue_cliente(db, s) or any(a.severidad != "INFO" for a in calcular(db, s))


def calcular_espera(db: Session, s: Solicitud, aprobada_en: datetime) -> datetime | None:
    if s.efectivo <= umbral_monto_alto(db):  # monto alto = MÁS que el umbral
        return None
    return aprobada_en + timedelta(hours=config(db, "espera_monto_alto_horas"))


def espera_hasta(db: Session, s: Solicitud) -> datetime | None:
    """Paso 9: hora desde la que se puede confirmar el titular (paso 5). Se fija al aprobar: cambiar después la
    configuración no acorta una espera que ya estaba corriendo."""
    if s.espera_desembolso_hasta is not None:
        return _aware(s.espera_desembolso_hasta)
    return None


def falta_confirmar_fondos(db: Session, s: Solicitud) -> bool:
    """El paso 4 se marcó sin fondos liberados y ahora corresponde exigirlos (aparecieron alertas)."""
    pago = marcados(db, s).get("pago")
    if pago is None or not exige_fondos_liberados(db, s):
        return False
    return not json.loads(pago.datos or "{}").get("fondos_liberados")


def bloqueo(db: Session, s: Solicitud, paso: Paso, hechos: dict[str, ChecklistPaso]) -> str | None:
    """Por qué no se puede marcar este paso ahora (None si se puede)."""
    if paso.clave in hechos:
        return "Ya está marcado."
    if paso.antes_de_aprobar and s.estado not in ("enviada", "en_revision"):
        return "Este paso es antes de aprobar."
    if not paso.antes_de_aprobar and s.estado != "aprobada":
        return "Primero hay que aprobar la solicitud."
    activos = pasos_activos()
    anteriores = activos[:activos.index(paso)]
    if faltan := [p.numero for p in anteriores if p.clave not in hechos]:
        return f"Antes hay que marcar el paso {faltan[0]}."
    if paso.clave in ("alertas", "pago", "titular") and pendientes(calcular(db, s)):
        # Una alerta que aparece entre aprobar y transferir frena la transferencia, no solo el cierre.
        return "Quedan alertas sin revisar: revisalas antes de seguir."
    if paso.clave == "titular" and (hasta := espera_hasta(db, s)) is not None and ahora() < hasta:
        return f"Monto alto: espera obligatoria hasta el {hasta.astimezone(ZONA_HORARIA):%d/%m/%Y a las %H:%M}."
    return None


def estado(db: Session, s: Solicitud) -> list[dict]:
    hechos = marcados(db, s)
    return [{"paso": p, "marcado": hechos.get(p.clave), "bloqueo": bloqueo(db, s, p, hechos),
             "datos": json.loads(hechos[p.clave].datos) if p.clave in hechos and hechos[p.clave].datos else {}}
            for p in pasos_activos()]


def _fecha_acreditacion(texto: str, s: Solicitud) -> datetime:
    try:
        cuando = datetime.fromisoformat(texto.strip()).replace(tzinfo=ZONA_HORARIA)
    except ValueError:
        raise AccionInvalida("Indicá la fecha y hora en que se acreditó el pago.") from None
    # El campo datetime-local tiene precisión de minutos: un minuto de tolerancia contra el envío.
    if not _aware(s.creada_en) - timedelta(minutes=1) <= cuando <= ahora() + timedelta(minutes=5):
        raise AccionInvalida("La fecha de acreditación tiene que estar entre el envío de la solicitud y ahora.")
    return cuando


def marcar(db: Session, admin: Usuario, s: Solicitud, clave: str, form: dict[str, str]) -> Paso:
    paso = por_clave().get(clave)
    if paso is None:
        raise AccionInvalida("Ese paso no existe.")
    if (motivo := bloqueo(db, s, paso, marcados(db, s))) is not None:
        raise AccionInvalida(motivo)
    nota = texto_libre_valido(form.get("nota", ""), LARGO_NOTA)
    if nota is None:
        raise AccionInvalida(f"La nota admite hasta {LARGO_NOTA} caracteres y tiene que empezar con letra o número.")
    if paso.clave == "bcra" and not nota:
        raise AccionInvalida("Anotá qué consultaste y qué encontraste.")
    datos: dict = {}
    if paso.clave == "pago":
        datos["acreditado_en"] = _fecha_acreditacion(form.get("acreditado_en", ""), s).isoformat()
        datos["fondos_liberados"] = form.get("fondos_liberados") == "si"
        if exige_fondos_liberados(db, s) and not datos["fondos_liberados"]:
            raise AccionInvalida("Cliente nuevo o con alertas: se transfiere solo con los fondos ya liberados por "
                                 "Mercado Pago. Esperá la liberación.")
    if paso.clave == "titular" and form.get("coincide") != "si":
        raise AccionInvalida("Si el titular o el CUIT no coinciden con el CUIL, no se transfiere: rechazá la solicitud.")
    if paso.clave == "titular" and falta_confirmar_fondos(db, s) and form.get("fondos_liberados") != "si":
        raise AccionInvalida("Después del paso 4 aparecieron alertas: transferí solo con los fondos ya liberados "
                             "por Mercado Pago y confirmalo.")
    if paso.clave == "titular" and falta_confirmar_fondos(db, s):
        datos["fondos_liberados"] = True
    if paso.clave == "registro":
        pago_mp = (form.get("mp_pago_id") or "").strip()
        comprobante = (form.get("comprobante") or "").strip()
        if not _RE_PAGO_MP.fullmatch(pago_mp):
            raise AccionInvalida("El ID de pago de Mercado Pago son entre 6 y 20 números.")
        if not _RE_COMPROBANTE.fullmatch(comprobante):
            raise AccionInvalida("El número de comprobante o de operación de la transferencia (letras, números o guiones).")
        datos.update(mp_pago_id=pago_mp, comprobante=comprobante)
        if db.scalars(select(ChecklistPaso.id).where(
                ChecklistPaso.unico_hmac == indice_ciego("mp_pago", pago_mp))).first() is not None:
            raise AccionInvalida("Ese ID de pago de Mercado Pago ya está registrado en otra solicitud.")
    db.add(ChecklistPaso(solicitud_id=s.id, paso=paso.clave, marcado_por_id=admin.id, marcado_en=ahora(),
                         nota=nota or None, datos=json.dumps(datos) if datos else None,
                         unico_hmac=indice_ciego("mp_pago", datos["mp_pago_id"]) if paso.clave == "registro" else None))
    auditar(db, admin, "checklist_paso", "solicitud", s.id, paso=paso.clave)
    try:
        db.commit()
    except IntegrityError:  # doble envío
        db.rollback()
        raise AccionInvalida("Ese paso ya está marcado.") from None
    return paso


def _faltantes(db: Session, s: Solicitud, antes_de_aprobar: bool) -> list[str]:
    hechos = marcados(db, s)
    return [p.numero for p in pasos_activos() if (p.antes_de_aprobar or not antes_de_aprobar) and p.clave not in hechos]


def aprobar(db: Session, admin: Usuario, s: Solicitud) -> None:
    if s.estado not in ("enviada", "en_revision"):
        raise AccionInvalida("Solo se aprueba una solicitud enviada o en revisión.")
    if faltan := _faltantes(db, s, antes_de_aprobar=True):
        raise AccionInvalida(f"Para aprobar faltan los pasos {', '.join(faltan)}.")
    if pendientes(calcular(db, s)):
        raise AccionInvalida("Apareció una alerta nueva: revisala antes de aprobar.")
    momento = ahora()
    s.estado, s.aprobada_en, s.actualizada_en = "aprobada", momento, momento
    s.espera_desembolso_hasta = calcular_espera(db, s, momento)
    auditar(db, admin, "solicitud_aprobada", "solicitud", s.id)
    db.commit()


def finalizar(db: Session, admin: Usuario, s: Solicitud) -> None:
    if s.estado != "aprobada":
        raise AccionInvalida("Solo se finaliza una solicitud aprobada.")
    if faltan := _faltantes(db, s, antes_de_aprobar=False):
        raise AccionInvalida(f"Para finalizar faltan los pasos {', '.join(faltan)}.")
    if pendientes(calcular(db, s)):
        raise AccionInvalida("Apareció una alerta nueva: revisala antes de finalizar.")
    momento = ahora()
    s.estado, s.cerrada_en, s.actualizada_en = "finalizada", momento, momento
    auditar(db, admin, "solicitud_finalizada", "solicitud", s.id)
    db.commit()
