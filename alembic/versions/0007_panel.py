"""Panel de solicitudes: fechas de revisión, tope al enviar y auditoría sin actor

- `solicitud`: revision_iniciada_en, aprobada_en, cerrada_en y tope_al_enviar (filas viejas: nulo).
  `nota_revision` pasa a guardarse cifrada (la columna ya era texto; en producción no había notas).
- `auditoria.actor_id` acepta nulo: eventos sin cuenta conocida (login rechazado al panel).
- `configuracion`: valores que Luna edita (los valores por defecto viven en el código).
- `alerta_reconocida`: alertas calculadas que Luna revisó, con nota cifrada.
- `checklist_paso`: pasos del checklist de desembolso, con nota y datos cifrados.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-28
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("solicitud") as batch:
        batch.add_column(sa.Column("revision_iniciada_en", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("aprobada_en", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("cerrada_en", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("tope_al_enviar", sa.Numeric(12, 2)))
    with op.batch_alter_table("auditoria") as batch:
        batch.alter_column("actor_id", existing_type=sa.Uuid(), nullable=True)

    op.create_table(
        "configuracion",
        sa.Column("clave", sa.String(50), primary_key=True),
        sa.Column("valor", sa.String(50), nullable=False),
        sa.Column("actualizada_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actualizada_por_id", sa.Uuid(), sa.ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False),
    )
    op.create_table(
        "alerta_reconocida",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("solicitud_id", sa.Uuid(), sa.ForeignKey("solicitud.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("clave", sa.String(120), nullable=False),
        sa.Column("severidad", sa.String(10), nullable=False),
        sa.Column("nota", sa.Text(), nullable=False),
        sa.Column("reconocida_por_id", sa.Uuid(), sa.ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("reconocida_en", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("solicitud_id", "clave", name="uq_alerta_reconocida"),
    )
    op.create_index("ix_alerta_reconocida_solicitud_id", "alerta_reconocida", ["solicitud_id"])
    op.create_table(
        "checklist_paso",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("solicitud_id", sa.Uuid(), sa.ForeignKey("solicitud.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("paso", sa.String(20), nullable=False),
        sa.Column("marcado_por_id", sa.Uuid(), sa.ForeignKey("usuario.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("marcado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("nota", sa.Text()),
        sa.Column("datos", sa.Text()),
        sa.UniqueConstraint("solicitud_id", "paso", name="uq_checklist_paso"),
    )
    op.create_index("ix_checklist_paso_solicitud_id", "checklist_paso", ["solicitud_id"])


def downgrade() -> None:
    op.drop_index("ix_checklist_paso_solicitud_id", table_name="checklist_paso")
    op.drop_table("checklist_paso")
    op.drop_index("ix_alerta_reconocida_solicitud_id", table_name="alerta_reconocida")
    op.drop_table("alerta_reconocida")
    op.drop_table("configuracion")
    op.execute("DELETE FROM auditoria WHERE actor_id IS NULL")
    with op.batch_alter_table("auditoria") as batch:
        batch.alter_column("actor_id", existing_type=sa.Uuid(), nullable=False)
    with op.batch_alter_table("solicitud") as batch:
        batch.drop_column("tope_al_enviar")
        batch.drop_column("cerrada_en")
        batch.drop_column("aprobada_en")
        batch.drop_column("revision_iniciada_en")
