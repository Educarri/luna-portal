"""
Configuración que Luna edita desde /admin/configuracion. Si una clave no está en la base, vale el valor por defecto.
"""
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.panel import Configuracion
from app.models.usuario import Usuario
from app.services.auditoria import auditar
from app.services.sesiones import ahora


@dataclass(frozen=True)
class Parametro:
    clave: str
    titulo: str
    ayuda: str
    defecto: int
    minimo: int
    maximo: int
    unidad: str


PARAMETROS = {p.clave: p for p in (
    Parametro("espera_tras_rechazo_dias", "Espera después de un rechazo",
              "Días que tiene que esperar la misma persona (o la misma cuenta) para volver a pedir.", 7, 0, 365, "días"),
    Parametro("limite_diario_solicitudes", "Límite diario de solicitudes nuevas",
              "Al llegar a este número en el día, el portal deja de tomar solicitudes y te avisa por mail.",
              10, 1, 1000, "solicitudes"),
    Parametro("umbral_monto_alto", "Monto alto",
              "Si el efectivo es mayor a este monto, hay una espera obligatoria entre aprobar y transferir.", 300000, 0, 100_000_000, "$"),
    Parametro("espera_monto_alto_horas", "Espera para montos altos",
              "Horas entre aprobar y confirmar el titular del CBU (paso 5).", 24, 0, 720, "horas"),
    Parametro("ventana_exposicion_dias", "Ventana de exposición",
              "Lo finalizado en estos días más lo activo no debería superar el tope de la cuenta (alerta).",
              180, 1, 3650, "días"),
)}


def valor(db: Session, clave: str) -> int:
    fila = db.get(Configuracion, clave)
    return int(fila.valor) if fila is not None else PARAMETROS[clave].defecto


def valores(db: Session) -> dict[str, int]:
    return {clave: valor(db, clave) for clave in PARAMETROS}


class ConfiguracionInvalida(ValueError):
    def __init__(self, errores: dict[str, str]):
        super().__init__("Revisá los valores marcados.")
        self.errores = errores


def guardar(db: Session, admin: Usuario, form: dict[str, str]) -> list[str]:
    """Valida todo y guarda solo lo que cambió (cada cambio auditado). Devuelve las claves cambiadas."""
    errores, nuevos = {}, {}
    for clave, p in PARAMETROS.items():
        texto = (form.get(clave) or "").strip().replace(".", "")
        if not texto.isascii() or not texto.isdigit() or not p.minimo <= int(texto) <= p.maximo:
            errores[clave] = f"Un número entero entre {p.minimo} y {p.maximo}."
            continue
        nuevos[clave] = int(texto)
    if errores:
        raise ConfiguracionInvalida(errores)
    cambiadas = []
    for clave, nuevo in nuevos.items():
        anterior = valor(db, clave)
        if nuevo == anterior:
            continue
        fila = db.get(Configuracion, clave) or Configuracion(clave=clave)
        fila.valor, fila.actualizada_en, fila.actualizada_por_id = str(nuevo), ahora(), admin.id
        db.add(fila)
        auditar(db, admin, "configuracion_editada", "configuracion", clave, anterior=anterior, nuevo=nuevo)
        cambiadas.append(clave)
    db.commit()
    return cambiadas


def umbral_monto_alto(db: Session) -> Decimal:
    return Decimal(valor(db, "umbral_monto_alto"))
