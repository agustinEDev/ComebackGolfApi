"""the organiser approves each entry that comes through a tournament's invite link

ADR-066 (Agustin, 11 dic 2026): el organizador de un torneo puede pedir que cada entrada
por su enlace de invitacion sea una solicitud que el aprueba o rechaza.

- `invite_links.requires_approval`: apagado (false) en todos los enlaces de antes, que
  dejan entrar directo como hasta ahora.

- `ix_invite_links_target_created_at`: el ultimo enlace de un destino (`last_for_target`,
  del que se hereda la aprobacion al sacar uno nuevo), sin recorrer todos los anulados.

Una columna no nula con valor por defecto constante (solo catalogo) y un indice sobre una
tabla que aun no ha salido a produccion (vacia alli): van en la transaccion, sin
CONCURRENTLY, y no leen nada, asi que vale en modo offline (`--sql`).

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
    op.create_index(
        "ix_invite_links_target_created_at",
        "invite_links",
        ["target_kind", "target_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_invite_links_target_created_at", table_name="invite_links")
    op.drop_column("invite_links", "requires_approval")
