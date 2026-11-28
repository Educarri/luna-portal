"""Sesión de admin (corta, con auth_time) y auditoría de /admin

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-28
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("sesion") as batch:
        batch.add_column(sa.Column("es_admin", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("auth_time", sa.DateTime(timezone=True)))

    op.create_table(
        "auditoria",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("creado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("accion", sa.String(50), nullable=False),
        sa.Column("objeto_tipo", sa.String(30)),
        sa.Column("objeto_id", sa.String(40)),
        sa.Column("detalle", sa.JSON(), nullable=False),
    )
    op.create_index("ix_auditoria_creado_en", "auditoria", ["creado_en"])
    op.create_index("ix_auditoria_actor_id", "auditoria", ["actor_id"])


def downgrade() -> None:
    op.drop_index("ix_auditoria_actor_id", table_name="auditoria")
    op.drop_index("ix_auditoria_creado_en", table_name="auditoria")
    op.drop_table("auditoria")
    with op.batch_alter_table("sesion") as batch:
        batch.drop_column("auth_time")
        batch.drop_column("es_admin")
