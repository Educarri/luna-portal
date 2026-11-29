"""
Invitaciones del piloto cerrado: crear (desde /admin), usar (el cliente, al entrar con Google), revocar y topes.

- El token en claro existe una sola vez: se devuelve al crearla para armar el link y no se guarda.
- Abrir el link no la consume (WhatsApp lo abre para la vista previa): se consume al atarla a una cuenta,
  con un UPDATE condicional (pendiente y no vencida) que gana una sola cuenta aunque lleguen dos a la vez.
- Al cliente nunca se le dice por qué un link no es válido (usado, vencido o revocado: el mismo mensaje).
"""
import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import INVITACION_VIGENCIA, SIM_MONTO_MAX, SIM_MONTO_MIN
from app.models.invitacion import Invitacion
from app.models.usuario import Usuario
from app.services.auditoria import auditar
from app.services.intentos import registrar_intento
from app.services.sesiones import _aware, ahora
from app.services.simulador import SimulacionInvalida, parsear_monto
from app.services.validaciones import nombre_valido, texto_libre_valido

_RE_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,100}")
LARGO_RECOMENDADO = 120
LARGO_NOTA = 500


class InvitacionInvalida(ValueError):
    """Datos del formulario de /admin. El mensaje se muestra a Luna."""

    def __init__(self, errores: dict[str, str]):
        super().__init__("Revisá los datos marcados.")
        self.errores = errores


class ResultadoUso(Enum):
    USADA = "usada"                  # quedó atada a esta cuenta (o ya lo estaba)
    YA_HABILITADA = "ya_habilitada"  # la cuenta ya tenía otra invitación: esta no se consume
    NO_VALIDA = "no_valida"          # no existe, usada por otra cuenta, vencida o revocada


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def estado_vigente(inv: Invitacion) -> str:
    if inv.estado == "pendiente" and ahora() >= _aware(inv.vence_en):
        return "vencida"
    return inv.estado


def buscar_por_token(db: Session, token: str) -> Invitacion | None:
    if not _RE_TOKEN.fullmatch(token or ""):
        return None
    return buscar_por_hash(db, hash_token(token))


def buscar_por_hash(db: Session, token_hash: str) -> Invitacion | None:
    return db.scalars(select(Invitacion).where(Invitacion.token_hash == token_hash)).first()


def invitacion_de(db: Session, usuario: Usuario) -> Invitacion | None:
    return db.scalars(select(Invitacion).where(Invitacion.usuario_id == usuario.id)).first()


def esta_habilitado(usuario: Usuario) -> bool:
    return usuario.tope_efectivo is not None


# ── Alta (admin) ──────────────────────────────────────────────────────────
@dataclass(frozen=True)
class DatosInvitacion:
    nombre: str
    apellido: str
    recomendado_por_texto: str
    recomendado_por_usuario_id: uuid.UUID | None
    tope: Decimal
    nota: str


def clientes_habilitados(db: Session) -> list[tuple[Usuario, Invitacion]]:
    """Cuentas que ya usaron su invitación (para elegir "recomendado por")."""
    filas = db.execute(
        select(Usuario, Invitacion).join(Invitacion, Invitacion.usuario_id == Usuario.id).order_by(Invitacion.usada_en)
    ).all()
    return [(u, i) for u, i in filas]


def validar_datos_invitacion(db: Session, form: dict[str, str]) -> DatosInvitacion:
    errores: dict[str, str] = {}
    nombre = nombre_valido(form.get("nombre", ""))
    if nombre is None:
        errores["nombre"] = "Nombre como figura en el DNI (solo letras)."
    apellido = nombre_valido(form.get("apellido", ""))
    if apellido is None:
        errores["apellido"] = "Apellido como figura en el DNI (solo letras)."

    recomendado_texto = texto_libre_valido(form.get("recomendado_por_texto", ""), LARGO_RECOMENDADO)
    if recomendado_texto is None:
        errores["recomendado_por_texto"] = f"Hasta {LARGO_RECOMENDADO} caracteres; tiene que empezar con una letra."
    recomendado_id = None
    elegido = (form.get("recomendado_por_usuario_id") or "").strip()
    if elegido:
        try:
            recomendado_id = uuid.UUID(elegido)
        except ValueError:
            recomendado_id = None
        if recomendado_id is None or db.scalars(
            select(Invitacion.id).where(Invitacion.usuario_id == recomendado_id)
        ).first() is None:
            errores["recomendado_por_usuario_id"] = "Elegí un cliente de la lista."
            recomendado_id = None
    if not recomendado_texto and recomendado_id is None and "recomendado_por_texto" not in errores:
        errores["recomendado_por_texto"] = "Contá quién lo recomienda (o elegí un cliente)."

    try:
        tope = parsear_monto(form.get("tope", ""))
        if not SIM_MONTO_MIN <= tope <= SIM_MONTO_MAX:
            raise SimulacionInvalida("fuera de rango")
    except SimulacionInvalida:
        errores["tope"] = "Ingresá un monto entre el mínimo y el máximo del simulador."
        tope = None

    nota = texto_libre_valido(form.get("nota", ""), LARGO_NOTA)
    if nota is None:
        errores["nota"] = f"Hasta {LARGO_NOTA} caracteres; tiene que empezar con una letra o número."

    if errores:
        raise InvitacionInvalida(errores)
    return DatosInvitacion(nombre=nombre, apellido=apellido, recomendado_por_texto=recomendado_texto,
                           recomendado_por_usuario_id=recomendado_id, tope=tope, nota=nota)


def crear_invitacion(db: Session, admin: Usuario, datos: DatosInvitacion) -> tuple[Invitacion, str]:
    """Devuelve la invitación y el token en claro (para el link; no se guarda en ningún lado)."""
    token = secrets.token_urlsafe(32)
    momento = ahora()
    inv = Invitacion(
        token_hash=hash_token(token),
        estado="pendiente",
        nombre=datos.nombre,
        apellido=datos.apellido,
        recomendado_por_texto=datos.recomendado_por_texto or None,
        recomendado_por_usuario_id=datos.recomendado_por_usuario_id,
        nota=datos.nota or None,
        tope=datos.tope,
        creada_en=momento,
        creada_por_id=admin.id,
        vence_en=momento + INVITACION_VIGENCIA,
    )
    db.add(inv)
    db.flush()
    auditar(db, admin, "invitacion_creada", "invitacion", inv.id, tope=str(datos.tope),
            recomendado_por_usuario_id=str(datos.recomendado_por_usuario_id) if datos.recomendado_por_usuario_id else None)
    db.commit()
    return inv, token


def revocar_invitacion(db: Session, admin: Usuario, inv: Invitacion) -> bool:
    """Solo una pendiente (vencida o no). Una usada no se revoca: para eso está el tope de la cuenta."""
    resultado = db.execute(
        update(Invitacion).where(Invitacion.id == inv.id, Invitacion.estado == "pendiente")
        .values(estado="revocada", revocada_en=ahora())
    )
    if resultado.rowcount != 1:
        db.rollback()
        return False
    auditar(db, admin, "invitacion_revocada", "invitacion", inv.id)
    db.commit()
    db.refresh(inv)
    return True


def editar_tope(db: Session, admin: Usuario, inv: Invitacion, texto: str) -> Decimal:
    """Pendiente: cambia el tope de la invitación. Usada: cambia el tope de la cuenta (es de la cuenta, no del DNI);
    si la cuenta estaba deshabilitada, la rehabilita. Vencida o revocada: no tiene tope."""
    try:
        nuevo = parsear_monto(texto)
    except SimulacionInvalida as exc:
        raise InvitacionInvalida({"tope": "Ingresá un monto en pesos, sin centavos."}) from exc
    if not SIM_MONTO_MIN <= nuevo <= SIM_MONTO_MAX:
        raise InvitacionInvalida({"tope": "El tope tiene que estar entre el mínimo y el máximo del simulador."})

    if inv.estado == "usada" and inv.usuario is not None:
        cuenta = inv.usuario
        anterior, rehabilitada = cuenta.tope_efectivo, cuenta.deshabilitada_en is not None
        cuenta.tope_efectivo = nuevo
        cuenta.deshabilitada_en = None  # la nota queda como "último motivo de deshabilitación" (cifrada)
        auditar(db, admin, "tope_editado", "usuario", cuenta.id, anterior=str(anterior), nuevo=str(nuevo),
                rehabilitada=rehabilitada)
        db.commit()
        return nuevo
    if estado_vigente(inv) != "pendiente":
        raise InvitacionInvalida({"tope": "Una invitación vencida o revocada no tiene tope."})
    anterior = inv.tope
    # Condicional: si justo la están usando, el cambio tiene que ir a la cuenta, no a la invitación.
    resultado = db.execute(
        update(Invitacion).where(Invitacion.id == inv.id, Invitacion.estado == "pendiente").values(tope=nuevo)
        .execution_options(synchronize_session=False)
    )
    if resultado.rowcount != 1:
        db.rollback()
        db.refresh(inv)
        return editar_tope(db, admin, inv, texto)
    auditar(db, admin, "tope_editado", "invitacion", inv.id, anterior=str(anterior), nuevo=str(nuevo))
    db.commit()
    db.refresh(inv)
    return nuevo


def deshabilitar_cuenta(db: Session, admin: Usuario, inv: Invitacion, texto_nota: str) -> None:
    """Saca el tope de una cuenta que ya usó su invitación (link reenviado o robado, cuenta equivocada).
    La cuenta vuelve a "puede mirar pero no pedir". Luna la rehabilita poniéndole un tope."""
    if inv.estado != "usada" or inv.usuario is None:
        raise InvitacionInvalida({"nota": "Solo se deshabilita una cuenta que ya usó su invitación."})
    cuenta = inv.usuario
    if cuenta.deshabilitada_en is not None:
        raise InvitacionInvalida({"nota": "Esa cuenta ya está deshabilitada."})
    nota = texto_libre_valido(texto_nota, LARGO_NOTA)
    if not nota:
        raise InvitacionInvalida({"nota": "Contá por qué la deshabilitás (queda registrado)."})
    anterior = cuenta.tope_efectivo
    cuenta.tope_efectivo = None
    cuenta.deshabilitada_en = ahora()
    cuenta.nota_deshabilitacion = nota  # cifrada; la auditoría lleva solo el tope anterior
    auditar(db, admin, "cuenta_deshabilitada", "usuario", cuenta.id, tope_anterior=str(anterior))
    db.commit()


# ── Uso (cliente) ─────────────────────────────────────────────────────────
def usar_invitacion(db: Session, token_hash: str, usuario: Usuario, ip: str) -> ResultadoUso:
    """Ata la invitación a la cuenta. Cada intento que no sirve queda en `intento_rechazado`."""
    inv = buscar_por_hash(db, token_hash)
    if inv is not None and inv.usuario_id == usuario.id:
        return ResultadoUso.USADA  # volvió a abrir su propio link: no es un reuso
    if usuario.deshabilitada_en is not None:
        # Luna la deshabilitó: otro link no la rehabilita (eso lo decide Luna desde el panel).
        registrar_intento(db, usuario, "invitacion_cuenta_deshabilitada", ip, invitacion_id=inv.id if inv else None)
        return ResultadoUso.NO_VALIDA
    if esta_habilitado(usuario) or invitacion_de(db, usuario) is not None:
        # Una cuenta habilitada que junta links ajenos: el link no se consume (queda para su destinatario).
        registrar_intento(db, usuario, "invitacion_cuenta_ya_habilitada", ip, invitacion_id=inv.id if inv else None)
        return ResultadoUso.YA_HABILITADA
    if inv is None:
        registrar_intento(db, usuario, "invitacion_no_valida", ip)
        return ResultadoUso.NO_VALIDA

    momento = ahora()
    try:
        # RETURNING: el tope se lee en el mismo UPDATE (si Luna lo cambia en ese instante, no queda el viejo).
        fila = db.execute(
            update(Invitacion)
            .where(Invitacion.id == inv.id, Invitacion.estado == "pendiente", Invitacion.vence_en > momento)
            .values(estado="usada", usuario_id=usuario.id, usada_en=momento)
            .returning(Invitacion.tope)
            .execution_options(synchronize_session=False)
        ).first()
    except IntegrityError:
        # La misma cuenta usando dos links a la vez: `usuario_id` único deja pasar solo uno.
        db.rollback()
        return ResultadoUso.YA_HABILITADA
    if fila is None:
        db.rollback()
        db.refresh(inv)
        motivo = "invitacion_reuso" if inv.estado == "usada" else "invitacion_no_valida"
        registrar_intento(db, usuario, motivo, ip, invitacion_id=inv.id)
        return ResultadoUso.NO_VALIDA
    usuario.tope_efectivo = fila.tope
    db.commit()
    db.refresh(inv)
    return ResultadoUso.USADA


# ── Cadena "recomendado por" ──────────────────────────────────────────────
def cadena_recomendaciones(db: Session, inv: Invitacion, maximo: int = 5) -> list[Invitacion]:
    """Invitaciones de quién lo recomendó, de quién recomendó a esa persona, etc. (sin ciclos)."""
    cadena: list[Invitacion] = []
    vistos = {inv.id}
    actual = inv
    while actual.recomendado_por_usuario_id and len(cadena) < maximo:
        anterior = db.scalars(select(Invitacion).where(Invitacion.usuario_id == actual.recomendado_por_usuario_id)).first()
        if anterior is None or anterior.id in vistos:
            break
        cadena.append(anterior)
        vistos.add(anterior.id)
        actual = anterior
    return cadena


def recomendados_por(db: Session, usuario_id: uuid.UUID) -> int:
    """Cuántas invitaciones salieron recomendadas por esta cuenta."""
    return len(db.scalars(select(Invitacion.id).where(Invitacion.recomendado_por_usuario_id == usuario_id)).all())


def arbol_recomendados(db: Session, usuario_id: uuid.UUID, profundidad: int = 5) -> list[dict]:
    """Descendientes de una cuenta ("recomendó a… que recomendó a…"), con el resultado de cada uno."""
    from app.models.solicitud import Solicitud  # evita import circular (solicitudes → invitaciones)

    def rama(uid: uuid.UUID, nivel: int, vistos: set) -> list[dict]:
        if nivel > profundidad:
            return []
        nodos = []
        for inv in db.scalars(select(Invitacion).where(Invitacion.recomendado_por_usuario_id == uid)
                              .order_by(Invitacion.creada_en)):
            if inv.id in vistos:
                continue
            vistos.add(inv.id)
            estados: dict[str, int] = {}
            if inv.usuario_id:
                for estado in db.scalars(select(Solicitud.estado).where(Solicitud.usuario_id == inv.usuario_id)):
                    estados[estado] = estados.get(estado, 0) + 1
            nodos.append({
                "inv": inv,
                "estado": estado_vigente(inv),
                "solicitudes": estados,
                "deshabilitada": bool(inv.usuario and inv.usuario.deshabilitada_en),
                "hijos": rama(inv.usuario_id, nivel + 1, vistos) if inv.usuario_id else [],
            })
        return nodos

    return rama(usuario_id, 1, set())
