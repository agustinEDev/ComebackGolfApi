"""add round opening notices

Las aperturas de la anotación ya avisadas al móvil (ADR-063): la tabla
`round_opening_notices`, una fila por ronda y hora de apertura (clave primaria
compuesta). La tarea de las aperturas la apunta en la misma transacción que encola los
avisos silenciosos de sus jugadores, con ON CONFLICT DO NOTHING: una apertura se avisa
una vez, con varios procesos o tras un reinicio. Cuelga de `rounds` en cascada.

Compatibilidad: aditiva. La release anterior no conoce la tabla, y sus borrados de
rondas la vacían en cascada sin saberlo.

Downgrade: borra la tabla; las aperturas del día volverían a avisarse una vez.

Revision ID: f8c2d4e6a1b3
Revises: a9c3e5f7b2d4
Create Date: 2026-12-04

"""

import sqlalchemy as sa

from alembic import op

revision = "f8c2d4e6a1b3"
down_revision = "a9c3e5f7b2d4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Una tabla nueva: solo la clave ajena toca `rounds` (un bloqueo breve). Mejor fallar
    # a los 5 s que dejar la anotación en cola. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "round_opening_notices",
        sa.Column("round_id", sa.CHAR(36), nullable=False),
        sa.Column("opens_at", sa.DateTime(), nullable=False),
        sa.Column("notified_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("round_id", "opens_at"),
        sa.ForeignKeyConstraint(["round_id"], ["rounds.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("round_opening_notices")
