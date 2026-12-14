"""when the organiser removed or rejected an enrolment

ADR-066 (Agustin, 11 dic 2026): a quien el organizador quito o rechazo, el enlace de
invitacion solo le deja volver con una invitacion mandada DESPUES de quitarle.

- `enrollments.removed_at`: cuando la cerro el organizador (nula si no, o si le readmitio).
  Las ya cerradas por el organizador toman su `updated_at`, la mejor fecha que hay (la
  funcion aun no ha salido a produccion: alli no hay ninguna).

Una columna nula (solo catalogo) y un UPDATE de las pocas filas marcadas: van en la
transaccion, y valen en modo offline (`--sql`).

Revision ID: a9c1e3f5b7d8
Revises: f1a3c5e7b9d2
Create Date: 2026-12-11

"""

import sqlalchemy as sa
from alembic import op

revision = "a9c1e3f5b7d8"
down_revision = "f1a3c5e7b9d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("enrollments", sa.Column("removed_at", sa.DateTime(), nullable=True))
    op.execute(
        "UPDATE enrollments SET removed_at = updated_at "
        "WHERE removed_by_organizer AND removed_at IS NULL"
    )


def downgrade() -> None:
    op.drop_column("enrollments", "removed_at")
