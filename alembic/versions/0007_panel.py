"""Panel de solicitudes: fechas de revisión, tope al enviar y auditoría sin actor

- `solicitud`: revision_iniciada_en, aprobada_en, cerrada_en y tope_al_enviar (filas viejas: nulo).
  `nota_revision` pasa a guardarse cifrada (la columna ya era texto; en producción no había notas).
- `auditoria.actor_id` acepta nulo: eventos sin cuenta conocida (login rechazado al panel).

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


def downgrade() -> None:
    op.execute("DELETE FROM auditoria WHERE actor_id IS NULL")
    with op.batch_alter_table("auditoria") as batch:
        batch.alter_column("actor_id", existing_type=sa.Uuid(), nullable=False)
    with op.batch_alter_table("solicitud") as batch:
        batch.drop_column("tope_al_enviar")
        batch.drop_column("cerrada_en")
        batch.drop_column("aprobada_en")
        batch.drop_column("revision_iniciada_en")
