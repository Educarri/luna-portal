"""Invitaciones del piloto cerrado, tope por cuenta e intentos rechazados

- `invitacion`: token solo como hash, un solo uso, vence a los 7 días; nombre, recomendado y nota cifrados.
- `usuario.tope_efectivo`: tope de la cuenta (None = sin invitación: puede mirar pero no pedir).
- `intento_rechazado`: sin datos en claro (índices ciegos, IP cifrada, referencias).

Las cuentas que ya existían quedan sin invitación: para pedir necesitan un link de Luna.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-28
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

INDICES_INTENTO = ("usuario_id", "dni_hmac", "cuil_hmac", "cbu_hmac", "telefono_hmac", "ip_hmac",
                   "solicitud_existente_id", "invitacion_id")


def upgrade() -> None:
    with op.batch_alter_table("usuario") as batch:
        batch.add_column(sa.Column("tope_efectivo", sa.Numeric(12, 2)))
        batch.add_column(sa.Column("deshabilitada_en", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("nota_deshabilitacion", sa.Text()))

    op.create_table(
        "invitacion",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("estado", sa.String(12), nullable=False),
        sa.Column("nombre", sa.Text(), nullable=False),
        sa.Column("apellido", sa.Text(), nullable=False),
        sa.Column("recomendado_por_texto", sa.Text()),
        sa.Column("recomendado_por_usuario_id", sa.Uuid(), sa.ForeignKey("usuario.id", ondelete="RESTRICT")),
        sa.Column("nota", sa.Text()),
        sa.Column("tope", sa.Numeric(12, 2), nullable=False),
        sa.Column("creada_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("creada_por_id", sa.Uuid(), sa.ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("vence_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("usuario_id", sa.Uuid(), sa.ForeignKey("usuario.id", ondelete="RESTRICT"), unique=True),
        sa.Column("usada_en", sa.DateTime(timezone=True)),
        sa.Column("revocada_en", sa.DateTime(timezone=True)),
        sa.CheckConstraint("estado IN ('pendiente', 'usada', 'revocada')", name="ck_invitacion_estado"),
        sa.CheckConstraint("tope > 0", name="ck_invitacion_tope"),
    )
    op.create_index("ix_invitacion_recomendado_por_usuario_id", "invitacion", ["recomendado_por_usuario_id"])

    op.create_table(
        "intento_rechazado",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("creado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("usuario_id", sa.Uuid(), sa.ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("motivo", sa.String(40), nullable=False),
        sa.Column("dni_hmac", sa.String(64)),
        sa.Column("cuil_hmac", sa.String(64)),
        sa.Column("cbu_hmac", sa.String(64)),
        sa.Column("telefono_hmac", sa.String(64)),
        sa.Column("ip", sa.Text(), nullable=False),
        sa.Column("ip_hmac", sa.String(64), nullable=False),
        sa.Column("efectivo", sa.Numeric(12, 2)),
        sa.Column("solicitud_existente_id", sa.Uuid(), sa.ForeignKey("solicitud.id", ondelete="RESTRICT")),
        sa.Column("invitacion_id", sa.Uuid(), sa.ForeignKey("invitacion.id", ondelete="RESTRICT")),
        sa.CheckConstraint(
            "motivo IN ('sin_invitacion', 'invitacion_reuso', 'cuil_con_solicitud_activa', 'supera_tope', "
            "'invitacion_no_valida', 'invitacion_cuenta_ya_habilitada', 'invitacion_cuenta_deshabilitada', "
            "'espera_tras_rechazo', 'limite_diario')",
            name="ck_intento_motivo",
        ),
    )
    for columna in INDICES_INTENTO:
        op.create_index(f"ix_intento_rechazado_{columna}", "intento_rechazado", [columna])


def downgrade() -> None:
    for columna in reversed(INDICES_INTENTO):
        op.drop_index(f"ix_intento_rechazado_{columna}", table_name="intento_rechazado")
    op.drop_table("intento_rechazado")
    op.drop_index("ix_invitacion_recomendado_por_usuario_id", table_name="invitacion")
    op.drop_table("invitacion")
    with op.batch_alter_table("usuario") as batch:
        batch.drop_column("nota_deshabilitacion")
        batch.drop_column("deshabilitada_en")
        batch.drop_column("tope_efectivo")
