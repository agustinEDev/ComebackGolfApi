"""add push outbox

La cola de avisos al móvil (ADR-063, parte 2): la tabla `push_outbox`. Cada fila nace en
la transacción de lo que la causa (una alerta con su motivo y sus datos, o solo el número
del icono) y la vacía la tarea de envío, que la reclama con un plazo (`lease_id`,
`leased_until`), la reintenta (`attempts`, `due_at`) y la cierra (`status`,
`finished_at`); `source_kind` y `source_id`, de dónde sale una alerta (al enviarla se mira
que siga ahí); `quiet_held` dice si la aplazaron las horas de silencio (esas no caducan
a las 12 h). Cuelga de `users` con borrado en cascada (con su índice por usuario), y un
índice único y parcial hace que solo espere un número por usuario: los que llegan se juntan
en él. Índices parciales para lo que se reclama, el último enviado de un grupo y la purga de
los terminados.

Y en `push_tokens`, `last_badge`: el último número del icono que llegó a ese dispositivo,
para no repetirlo en silencio. NULL en uno nuevo o con token nuevo: recibe el número.

Compatibilidad: aditiva. La release anterior no conoce la tabla, y sus borrados de
cuentas la vacían en cascada sin saberlo.

Downgrade: borra la tabla con los avisos por enviar (se pierden; no se reenvían) y la
columna de los tokens.

Revision ID: e7b1c3d5f9a2
Revises: d5a9b3e7f2c4
Create Date: 2026-12-04

"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "e7b1c3d5f9a2"
down_revision = "d5a9b3e7f2c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Una tabla nueva: solo la clave ajena toca `users` (un bloqueo breve). Mejor fallar a
    # los 5 s que dejar las peticiones en cola. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "push_outbox",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.CHAR(36), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("reason", sa.String(40), nullable=True),
        sa.Column(
            "params",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("actor_id", sa.String(36), nullable=True),
        sa.Column("group_key", sa.String(80), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("due_at", sa.DateTime(), nullable=False),
        sa.Column("lease_id", sa.UUID(), nullable=True),
        sa.Column("leased_until", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("source_kind", sa.String(20), nullable=True),
        sa.Column("source_id", sa.String(36), nullable=True),
        sa.Column("quiet_held", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.CheckConstraint("kind IN ('ALERT', 'BADGE')", name="ck_push_outbox_kind"),
        sa.CheckConstraint(
            "status IN ('PENDING', 'SENT', 'DROPPED')", name="ck_push_outbox_status"
        ),
        sa.CheckConstraint(
            "(kind = 'ALERT' AND reason IS NOT NULL) OR (kind = 'BADGE' AND reason IS NULL)",
            name="ck_push_outbox_reason",
        ),
    )
    op.create_index("ix_push_outbox_user_id", "push_outbox", ["user_id"])
    op.create_index(
        "uq_push_outbox_waiting_badge",
        "push_outbox",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'BADGE' AND status = 'PENDING' AND lease_id IS NULL"),
    )
    op.create_index(
        "ix_push_outbox_pending_due",
        "push_outbox",
        ["due_at"],
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_index(
        "ix_push_outbox_group_sent",
        "push_outbox",
        ["user_id", "group_key", "finished_at"],
        postgresql_where=sa.text("status = 'SENT' AND group_key IS NOT NULL"),
    )
    op.create_index(
        "ix_push_outbox_finished",
        "push_outbox",
        ["finished_at"],
        postgresql_where=sa.text("status <> 'PENDING'"),
    )
    op.add_column("push_tokens", sa.Column("last_badge", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("push_tokens", "last_badge")
    op.drop_table("push_outbox")
