"""Panel de solicitudes: fechas de revisión, tope al enviar y auditoría sin actor

- `solicitud`: revision_iniciada_en, aprobada_en, cerrada_en y tope_al_enviar (filas viejas: nulo).
  `nota_revision` pasa a guardarse cifrada (la columna ya era texto; en producción no había notas).
- `auditoria.actor_id` acepta nulo: eventos sin cuenta conocida (login rechazado al panel).
- `configuracion`: valores que Luna edita (los valores por defecto viven en el código).
- `alerta_reconocida`: alertas calculadas que Luna revisó, con nota cifrada.
- `checklist_paso`: pasos del checklist de desembolso, con nota y datos cifrados; `unico_hmac` (ID de pago de MP).
- `solicitud.integridad_mac` (S6, HMAC de la fila) y `espera_desembolso_hasta` (paso 9, se fija al aprobar).
  Backfill del MAC de las filas existentes; las notas de revisión que hubiera en claro se cifran.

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
        batch.add_column(sa.Column("integridad_mac", sa.String(64)))
        batch.add_column(sa.Column("espera_desembolso_hasta", sa.DateTime(timezone=True)))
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
        sa.Column("unico_hmac", sa.String(64), unique=True),
        sa.UniqueConstraint("solicitud_id", "paso", name="uq_checklist_paso"),
    )
    op.create_index("ix_checklist_paso_solicitud_id", "checklist_paso", ["solicitud_id"])
    _backfill_solicitudes()


def _backfill_solicitudes() -> None:
    """MAC de integridad de las filas existentes y cifrado de notas de revisión que estuvieran en claro.
    Lee solo las columnas que existen en esta revisión (no el modelo actual, que puede tener más)."""
    from types import SimpleNamespace

    from cryptography.fernet import InvalidToken

    from app.core.cifrado import cifrar, descifrar
    from app.services.revision import calcular_integridad

    cifradas = ("dni", "cuil", "cbu", "telefono", "nombre", "apellido", "fecha_nacimiento", "localidad")
    planas = ("id", "usuario_id", "efectivo", "total_tarjeta", "cuotas", "comision_mp", "margen", "tarjeta_marca",
              "tarjeta_ultimos4", "tope_al_enviar", "nota_revision")
    tabla = sa.table("solicitud", *[sa.column(c) for c in (*cifradas, *planas)], sa.column("integridad_mac"))
    bind = op.get_bind()
    for fila in bind.execute(sa.select(*[tabla.c[c] for c in (*cifradas, *planas)])).all():
        cambios = {}
        if fila.nota_revision is not None:
            try:
                descifrar(fila.nota_revision)
            except InvalidToken:
                cambios["nota_revision"] = cifrar(fila.nota_revision)
        datos = {c: descifrar(getattr(fila, c)) for c in cifradas}
        datos.update({c: getattr(fila, c) for c in planas})
        cambios["integridad_mac"] = calcular_integridad(SimpleNamespace(**datos))
        bind.execute(tabla.update().where(tabla.c.id == fila.id).values(**cambios))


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
