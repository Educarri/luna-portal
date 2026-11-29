"""
Datos de ejemplo para la demo local (`python -m app.cli demo`). Solo en PORTAL_ENTORNO=dev.

Crea clientes ficticios (cuentas "demo-…", emails @example.com) con invitaciones usadas y solicitudes enviadas
por los mismos servicios que usa el portal, así las alertas, los índices ciegos y la firma de integridad son reales:
- María Gómez: solicitud limpia.
- Carlos Díaz (rechazada) y Jorge Ruiz: mismo CBU con otro DNI → alerta ALTA en las dos.
- Lucía Fernández: el nombre coincide solo en parte con el de la invitación → INFO.
- Ana Torres: otra cuenta intentó pedir con su DNI → alerta ALTA "llamá a la titular".
Además deja una invitación pendiente para probar el recorrido del cliente con una cuenta de Google real.
Todos los datos son inventados (DNI, CUIL, CBU y teléfonos ficticios con dígitos verificadores válidos).
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.core.config import BASE_URL, ES_PROD
from app.db.session import SessionLocal
from app.models.usuario import Usuario
from app.services.invitaciones import DatosInvitacion, crear_invitacion, hash_token, usar_invitacion
from app.services.revision import rechazar
from app.services.simulador import simular
from app.services.solicitudes import Evidencia, SolicitudRechazada, crear_solicitud
from app.services.tarifas import tarifa_vigente
from app.services.validaciones import DatosSolicitud

PREFIJO = "demo-"


def cuil_de(dni: str, prefijo: str) -> str:
    base = f"{prefijo}{int(dni):08d}"
    resto = sum(int(d) * p for d, p in zip(base, (5, 4, 3, 2, 7, 6, 5, 4, 3, 2))) % 11
    verificador = 0 if resto == 0 else 11 - resto
    if verificador == 10:
        raise ValueError("DNI de ejemplo sin CUIL válido con ese prefijo")
    return base + str(verificador)


def cbu_de(entidad: str, cuenta: str) -> str:
    """CBU ficticio con sus dos dígitos verificadores (entidad de 3 dígitos, cuenta de 13)."""
    def dv(bloque, pesos):
        return str((10 - sum(int(d) * p for d, p in zip(bloque, pesos)) % 10) % 10)
    b1 = f"{entidad}0001"
    b2 = cuenta.zfill(13)
    return b1 + dv(b1, (7, 1, 3, 9, 7, 1, 3)) + b2 + dv(b2, (3, 9, 7, 1, 3, 9, 7, 1, 3, 9, 7, 1, 3))


@dataclass
class Persona:
    clave: str
    nombre: str
    apellido: str
    dni: str
    prefijo: str
    telefono: str
    localidad: str
    cbu: str
    efectivo: str
    cuotas: int
    invitacion: tuple[str, str] | None = None  # nombre y apellido que cargó Luna (si difiere)

    def datos(self) -> DatosSolicitud:
        return DatosSolicitud(nombre=self.nombre, apellido=self.apellido, dni=self.dni,
                              cuil=cuil_de(self.dni, self.prefijo), fecha_nacimiento=date(1985, 6, 15),
                              telefono=self.telefono, localidad=self.localidad, cbu=self.cbu,
                              tarjeta_marca="visa", tarjeta_ultimos4="4242")


CBU_COMPARTIDO = cbu_de("285", "1234567")
PERSONAS = [
    Persona("maria", "María", "Gómez", "28111222", "27", "+5491140001111", "La Plata, Buenos Aires",
            cbu_de("007", "7654321"), "80000", 6),
    Persona("carlos", "Carlos", "Díaz", "30222333", "20", "+5491140002222", "Quilmes, Buenos Aires",
            CBU_COMPARTIDO, "150000", 3),
    Persona("jorge", "Jorge", "Ruiz", "31333445", "20", "+5491140003333", "Berazategui, Buenos Aires",
            CBU_COMPARTIDO, "120000", 6),
    Persona("lucia", "Lucía", "Fernández", "29444555", "27", "+5491140004444", "Ensenada, Buenos Aires",
            cbu_de("011", "1112223"), "60000", 12, invitacion=("Lucía", "Martínez")),
    Persona("ana", "Ana", "Torres", "33555666", "27", "+5491140005555", "City Bell, Buenos Aires",
            cbu_de("072", "4445556"), "100000", 6),
]


def _usuario(db, clave: str, nombre: str) -> Usuario:
    usuario = Usuario(google_sub=f"{PREFIJO}{clave}", email=f"{PREFIJO}{clave}@example.com", nombre=nombre)
    db.add(usuario)
    db.commit()
    return usuario


def cargar() -> int:
    if ES_PROD:
        print("Los datos de demo solo se cargan en desarrollo (PORTAL_ENTORNO=dev).")
        return 2
    with SessionLocal() as db:
        if db.scalars(select(Usuario).where(Usuario.google_sub.like(f"{PREFIJO}%"))).first() is not None:
            print("Ya hay datos de demo en esta base. Para empezar de cero, borrá portal_dev.db y corré "
                  "`alembic upgrade head` antes de este comando.")
            return 1
        if tarifa_vigente(db, 6) is None:
            print("No hay tarifas cargadas: corré primero `alembic upgrade head`.")
            return 1
        luna = _usuario(db, "luna", "Luna (demo)")  # solo figura como creadora de las invitaciones de ejemplo
        evidencia = Evidencia(ip="127.0.0.1", user_agent="Demo local")
        creadas = {}
        for p in PERSONAS:
            cuenta = _usuario(db, p.clave, f"{p.nombre} {p.apellido}")
            nombre_inv, apellido_inv = p.invitacion or (p.nombre, p.apellido)
            _, token = crear_invitacion(db, luna, DatosInvitacion(
                nombre=nombre_inv, apellido=apellido_inv, recomendado_por_texto="Clienta de siempre",
                recomendado_por_usuario_id=None, tope=Decimal("300000"), nota=""))
            usar_invitacion(db, hash_token(token), cuenta, "127.0.0.1")
            tarifa = tarifa_vigente(db, p.cuotas)
            sim = simular(Decimal(p.efectivo), p.cuotas, Decimal(tarifa.comision_mp), Decimal(tarifa.margen))
            creadas[p.clave] = crear_solicitud(db, cuenta, p.datos(), sim, tarifa, evidencia)
            if p.clave == "carlos":
                rechazar(db, luna, creadas["carlos"], "Ejemplo de demo: no se pudo confirmar la identidad")

        # Otra cuenta intenta pedir con el DNI de Ana mientras su solicitud está activa → alerta ALTA.
        intrusa = _usuario(db, "intrusa", "Cuenta desconocida")
        _, token = crear_invitacion(db, luna, DatosInvitacion(
            nombre="Laura", apellido="Sosa", recomendado_por_texto="Conocida de una clienta",
            recomendado_por_usuario_id=None, tope=Decimal("300000"), nota=""))
        usar_invitacion(db, hash_token(token), intrusa, "127.0.0.1")
        ana = next(p for p in PERSONAS if p.clave == "ana")
        tarifa = tarifa_vigente(db, 6)
        try:
            crear_solicitud(db, intrusa, ana.datos(), simular(Decimal("100000"), 6, Decimal(tarifa.comision_mp),
                                                               Decimal(tarifa.margen)), tarifa, evidencia)
        except SolicitudRechazada:
            pass  # es lo esperado: mensaje genérico e intento registrado

        # Invitación pendiente para probar el recorrido del cliente con una cuenta de Google real.
        _, token_prueba = crear_invitacion(db, luna, DatosInvitacion(
            nombre="Cliente", apellido="De Prueba", recomendado_por_texto="Demo",
            recomendado_por_usuario_id=None, tope=Decimal("300000"), nota="Para probar la demo"))

    print("Datos de demo cargados: 5 solicitudes de ejemplo (una rechazada) y un intento rechazado.")
    print("Link para probar el recorrido del cliente (vence en 7 días, un solo uso):")
    print(f"  {BASE_URL}/invitacion/{token_prueba}")
    return 0


def reiniciar() -> int:
    """Vacía la base de DESARROLLO (todo salvo las tarifas) y vuelve a cargar los datos de demo.
    Se borran también las cuentas reales que hayan entrado: al volver a entrar con Google se recrean solas."""
    from app.core.config import DATABASE_URL
    from app.db.session import Base
    import app.models  # noqa: F401  (registra todas las tablas)

    if ES_PROD or not DATABASE_URL.startswith("sqlite"):
        print("El reinicio de la demo solo corre en desarrollo y sobre la base SQLite local.")
        return 2
    with SessionLocal() as db:
        for tabla in reversed(Base.metadata.sorted_tables):  # hijas antes que padres (claves foráneas)
            if tabla.name != "tarjeta_tarifa":
                db.execute(tabla.delete())
        db.commit()
    print("Base de desarrollo vaciada (se conservaron las tarifas).")
    return cargar()
