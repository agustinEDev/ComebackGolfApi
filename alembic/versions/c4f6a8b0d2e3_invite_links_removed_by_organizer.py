"""who the organiser or the creator removed: the invite link does not let them back

ADR-066 (Agustin, 10 dic 2026): a quien quito o rechazo el organizador, el enlace de
invitacion no le deja volver; si le anade a mano o le invita, si.

- `enrollments.removed_by_organizer`: la cerro el organizador (le quito o rechazo su
  solicitud). Las de antes, false: no se sabe quien las cerro.
- `quick_matches.removed_by_creator_ids`: los participantes que quito el creador.
  Las de antes, lista vacia.

Dos columnas no nulas con valor por defecto constante (solo catalogo), sin indice: va en
la transaccion, sin CONCURRENTLY, y no lee nada, asi que vale en modo offline (`--sql`).

Revision ID: c4f6a8b0d2e3
Revises: a9c1e3f5b7d2
Create Date: 2026-12-10

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c4f6a8b0d2e3"
down_revision = "a9c1e3f5b7d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "enrollments",
        sa.Column("removed_by_organizer", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "quick_matches",
        sa.Column(
            "removed_by_creator_ids", postgresql.JSONB(), nullable=False, server_default="[]"
        ),
    )


def downgrade() -> None:
    op.drop_column("quick_matches", "removed_by_creator_ids")
    op.drop_column("enrollments", "removed_by_organizer")
