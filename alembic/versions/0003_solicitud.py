"""Solicitudes de adelanto con datos personales cifrados

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-27
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

ACTIVAS = sa.text("estado IN ('enviada', 'en_revision', 'aprobada')")


def upgrade() -> None:
    op.create_table(
        "solicitud",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("usuario_id", sa.Uuid(), sa.ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("estado", sa.String(20), nullable=False),
        sa.Column("creada_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actualizada_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("modalidad", sa.String(20), nullable=False),
        sa.Column("efectivo", sa.Numeric(12, 2), nullable=False),
        sa.Column("cuotas", sa.Integer(), nullable=False),
        sa.Column("total_tarjeta", sa.Numeric(12, 2), nullable=False),
        sa.Column("comision_mp", sa.Numeric(6, 4), nullable=False),
        sa.Column("margen", sa.Numeric(6, 4), nullable=False),
        sa.Column("tarifa_vigente_desde", sa.Date(), nullable=False),
        # Datos personales: texto cifrado con Fernet (app/core/cifrado.py)
        *[sa.Column(c, sa.Text(), nullable=False) for c in
          ("nombre", "apellido", "dni", "cuil", "fecha_nacimiento", "telefono", "localidad", "cbu")],
        sa.Column("dni_hmac", sa.String(64), nullable=False),
        sa.Column("cbu_hmac", sa.String(64), nullable=False),
        sa.Column("telefono_hmac", sa.String(64), nullable=False),
        sa.Column("tarjeta_marca", sa.String(20), nullable=False),
        sa.Column("tarjeta_ultimos4", sa.String(4), nullable=False),
        sa.Column("declaracion_titular", sa.Boolean(), nullable=False),
        sa.Column("terminos_version", sa.String(40), nullable=False),
        sa.Column("terminos_aceptados_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ip_origen", sa.Text(), nullable=False),
        sa.Column("user_agent", sa.String(300), nullable=False),
        sa.Column("alertas", sa.JSON(), nullable=False),
        sa.Column("nota_revision", sa.Text()),
        sa.CheckConstraint("estado IN ('enviada', 'en_revision', 'aprobada', 'rechazada', 'finalizada')", name="ck_solicitud_estado"),
    )
    op.create_index("ix_solicitud_usuario_id", "solicitud", ["usuario_id"])
    op.create_index("ix_solicitud_dni_hmac", "solicitud", ["dni_hmac"])
    op.create_index("ix_solicitud_cbu_hmac", "solicitud", ["cbu_hmac"])
    op.create_index("ix_solicitud_telefono_hmac", "solicitud", ["telefono_hmac"])
    op.create_index("uq_solicitud_activa_dni", "solicitud", ["dni_hmac"], unique=True,
                    postgresql_where=ACTIVAS, sqlite_where=ACTIVAS)
    op.create_index("uq_solicitud_activa_usuario", "solicitud", ["usuario_id"], unique=True,
                    postgresql_where=ACTIVAS, sqlite_where=ACTIVAS)


def downgrade() -> None:
    op.drop_table("solicitud")
