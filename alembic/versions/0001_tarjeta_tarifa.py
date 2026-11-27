"""Tabla tarjeta_tarifa con las tarifas iniciales

Comisión MP: 4,40 % + IVA (QR con tarjeta de crédito, liberación a 10 días; tablas públicas de marzo de 2026,
a confirmar con la cuenta de Luna). Margen de Luna: 15 % sobre el total cobrado.

Revision ID: 0001
Revises:
Create Date: 2026-11-26
"""
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

CUOTAS_INICIALES = (1, 3, 6, 9, 12)


def upgrade() -> None:
    tabla = op.create_table(
        "tarjeta_tarifa",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("cuotas", sa.Integer(), nullable=False),
        sa.Column("comision_mp", sa.Numeric(6, 4), nullable=False),
        sa.Column("margen", sa.Numeric(6, 4), nullable=False),
        sa.Column("vigente_desde", sa.Date(), nullable=False),
        sa.Column("creada_en", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("cuotas", "vigente_desde", name="uq_tarifa_cuotas_vigencia"),
        sa.CheckConstraint("cuotas >= 1", name="ck_tarifa_cuotas"),
        sa.CheckConstraint("comision_mp >= 0 AND comision_mp < 1", name="ck_tarifa_comision"),
        sa.CheckConstraint("margen >= 0 AND margen < 1", name="ck_tarifa_margen"),
    )
    op.bulk_insert(
        tabla,
        [
            {"cuotas": n, "comision_mp": Decimal("0.0440"), "margen": Decimal("0.1500"), "vigente_desde": date(2026, 11, 26)}
            for n in CUOTAS_INICIALES
        ],
    )


def downgrade() -> None:
    op.drop_table("tarjeta_tarifa")
