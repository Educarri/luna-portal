"""Índice ciego del CUIL (una solicitud activa por CUIL) y DNI canónico derivado del CUIL

- Agrega `cuil_hmac` con índice único parcial sobre las solicitudes activas.
- Backfill: descifra el CUIL de cada fila, deriva el DNI canónico (`str(int(cuil[2:10]))`) y reescribe
  `dni` (cifrado), `dni_hmac` y `cuil_hmac`. Así "01234567" y "1234567" quedan como el mismo DNI.
- Necesita `DATOS_CLAVE` y `DATOS_HMAC_CLAVE` del entorno (las mismas que usa la app).

Falla cerrado, sin datos personales en los mensajes (solo ids de solicitud):
- si un CUIL no se puede descifrar o no tiene 11 dígitos;
- si el `dni_hmac` guardado no coincide con el DNI descifrado: `DATOS_HMAC_CLAVE` no es la que generó los índices,
  y seguir reescribiría todo con otra clave (unicidad, alertas y tope de cliente nuevo quedarían ciegos);
- si un CBU o teléfono guardado no es ASCII (antes de R1 la validación aceptaba dígitos Unicode y ese índice
  ciego no es canónico);
- si el DNI canónico revela dos solicitudes activas de la misma persona: hay que rechazar a mano las que sobren
  (eran duplicados que la normalización vieja no detectaba), dejar nota de qué y por qué, y volver a correr la migración.

Se corre con la app detenida (ver README). En PostgreSQL además bloquea las escrituras en `solicitud` hasta el commit.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-28
"""
from collections import defaultdict

import sqlalchemy as sa
from alembic import op
from cryptography.fernet import InvalidToken

from app.core.cifrado import cifrar, descifrar, indice_ciego

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

ESTADOS_ACTIVOS = ("enviada", "en_revision", "aprobada")
ACTIVAS = sa.text("estado IN ('enviada', 'en_revision', 'aprobada')")
_DIGITOS = set("0123456789")


class MigracionAbortada(RuntimeError):
    """El mensaje lleva solo ids de solicitud, nunca datos personales."""


def _leer(fila) -> tuple[str, str]:
    try:
        cuil, dni_guardado = descifrar(fila.cuil), descifrar(fila.dni)
        cbu, telefono = descifrar(fila.cbu), descifrar(fila.telefono)
    except InvalidToken:
        raise MigracionAbortada(f"No se pudo descifrar la solicitud {fila.id}: revisar DATOS_CLAVE.") from None
    if len(cuil) != 11 or not set(cuil) <= _DIGITOS or int(cuil[2:10]) == 0:
        raise MigracionAbortada(f"El CUIL de la solicitud {fila.id} no tiene un formato válido.")
    if not set(cbu) <= _DIGITOS or not set(telefono) <= _DIGITOS | {"+"}:
        raise MigracionAbortada(f"El CBU o el teléfono de la solicitud {fila.id} no tienen un formato válido.")
    return cuil, dni_guardado


def _calcular(filas) -> list[dict]:
    nuevos = []
    for fila in filas:
        cuil, dni_guardado = _leer(fila)
        dni = str(int(cuil[2:10]))
        conocidos = {indice_ciego("dni", v) for v in (dni_guardado, dni_guardado.zfill(8), dni)}
        if fila.dni_hmac not in conocidos:
            raise MigracionAbortada(
                f"El índice del DNI de la solicitud {fila.id} no coincide: DATOS_HMAC_CLAVE no es la que generó los "
                "índices, o el DNI guardado tiene un formato inválido. No se modificó nada."
            )
        nuevos.append({"id": fila.id, "estado": fila.estado, "dni": dni,
                       "dni_hmac": indice_ciego("dni", dni), "cuil_hmac": indice_ciego("cuil", cuil)})
    return nuevos


def _verificar_duplicados_activos(nuevos: list[dict]) -> None:
    for campo in ("dni_hmac", "cuil_hmac"):
        grupos: dict[str, list] = defaultdict(list)
        for n in nuevos:
            if n["estado"] in ESTADOS_ACTIVOS:
                grupos[n[campo]].append(str(n["id"]))
        choques = [ids for ids in grupos.values() if len(ids) > 1]
        if choques:
            detalle = "; ".join(", ".join(sorted(ids)) for ids in choques)
            raise MigracionAbortada(
                f"Hay solicitudes activas de la misma persona: {detalle}. Rechazar a mano las que sobren "
                "(dejando nota de qué y por qué) y volver a correr la migración. No se modificó nada."
            )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Congela las escrituras desde la lectura hasta el commit (defensa si alguien migra con la app levantada).
        op.execute("LOCK TABLE solicitud IN SHARE ROW EXCLUSIVE MODE")
    solicitud = sa.table(
        "solicitud", sa.column("id", sa.Uuid()), sa.column("estado", sa.String(20)), sa.column("dni", sa.Text()),
        sa.column("cuil", sa.Text()), sa.column("cbu", sa.Text()), sa.column("telefono", sa.Text()),
        sa.column("dni_hmac", sa.String(64)), sa.column("cuil_hmac", sa.String(64)),
    )
    filas = bind.execute(sa.select(solicitud.c.id, solicitud.c.estado, solicitud.c.dni, solicitud.c.cuil,
                                   solicitud.c.cbu, solicitud.c.telefono, solicitud.c.dni_hmac)).all()
    # Todo se calcula y verifica en memoria antes de tocar la base.
    nuevos = _calcular(filas)
    _verificar_duplicados_activos(nuevos)

    op.add_column("solicitud", sa.Column("cuil_hmac", sa.String(64), nullable=True))
    for n in nuevos:
        bind.execute(
            solicitud.update().where(solicitud.c.id == n["id"]).values(
                dni=cifrar(n["dni"]), dni_hmac=n["dni_hmac"], cuil_hmac=n["cuil_hmac"],
            )
        )

    with op.batch_alter_table("solicitud") as batch:
        batch.alter_column("cuil_hmac", existing_type=sa.String(64), nullable=False)
    op.create_index("ix_solicitud_cuil_hmac", "solicitud", ["cuil_hmac"])
    op.create_index("uq_solicitud_activa_cuil", "solicitud", ["cuil_hmac"], unique=True,
                    postgresql_where=ACTIVAS, sqlite_where=ACTIVAS)


def downgrade() -> None:
    # `dni` y `dni_hmac` quedan en la forma canónica: son compatibles con el código anterior.
    op.drop_index("uq_solicitud_activa_cuil", table_name="solicitud")
    op.drop_index("ix_solicitud_cuil_hmac", table_name="solicitud")
    with op.batch_alter_table("solicitud") as batch:
        batch.drop_column("cuil_hmac")
