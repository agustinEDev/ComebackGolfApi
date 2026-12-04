"""add invitation expiry notices

Las invitaciones que caducaron solas, ya avisadas al móvil (ADR-063): la tabla
`invitation_expiry_notices`, una fila por invitación y caducidad (clave primaria
compuesta). La tarea de las aperturas la apunta en la misma transacción que encola el
aviso silencioso de su invitado, con ON CONFLICT DO NOTHING: una caducidad se avisa una
vez, con varios procesos o tras un reinicio. Cuelga de `invitations` en cascada.

Compatibilidad: aditiva. La release anterior no conoce la tabla, y sus borrados de
invitaciones la vacían en cascada sin saberlo.

Downgrade: borra la tabla; las caducidades del último día volverían a avisarse una vez.

Revision ID: b6d8f0a2c4e7
Revises: f8c2d4e6a1b3
Create Date: 2026-12-04

"""

import sqlalchemy as sa

from alembic import op

revision = "b6d8f0a2c4e7"
down_revision = "f8c2d4e6a1b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Una tabla nueva: solo la clave ajena toca `invitations` (un bloqueo breve). Mejor
    # fallar a los 5 s que dejar las invitaciones en cola. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "invitation_expiry_notices",
        sa.Column("invitation_id", sa.CHAR(36), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("notified_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("invitation_id", "expires_at"),
        sa.ForeignKeyConstraint(["invitation_id"], ["invitations.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("invitation_expiry_notices")
