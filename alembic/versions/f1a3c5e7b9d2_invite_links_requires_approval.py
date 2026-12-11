"""the organiser approves each entry that comes through a tournament's invite link

ADR-066 (Agustin, 11 dic 2026): el organizador de un torneo puede pedir que cada entrada
por su enlace de invitacion sea una solicitud que el aprueba o rechaza.

- `invite_links.requires_approval`: apagado (false) en todos los enlaces de antes, que
  dejan entrar directo como hasta ahora.

Una columna no nula con valor por defecto constante (solo catalogo), sin indice: va en la
transaccion, sin CONCURRENTLY, y no lee nada, asi que vale en modo offline (`--sql`).

Revision ID: f1a3c5e7b9d2
Revises: e6b8d0f2a4c6
Create Date: 2026-12-11

"""

import sqlalchemy as sa
from alembic import op

revision = "f1a3c5e7b9d2"
down_revision = "e6b8d0f2a4c6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "invite_links",
        sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_column("invite_links", "requires_approval")
