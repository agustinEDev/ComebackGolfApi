"""personal invite links: one per reserved slot, single use

ADR-067 (Agustin, 14 dic 2026): la partida rapida deja el enlace de grupo y cada invitado
por WhatsApp tiene su enlace personal, de un solo uso.

- `invite_links.parent_target_id`: en uno personal, su partida; su hueco va en `target_id`
  (nulo: uno de grupo). Asi el indice unico de siempre (uno vivo por `target_id`) vale para
  los dos, y la version anterior, que sigue sirviendo durante el despliegue, inserta con su
  `ON CONFLICT` de siempre: no se toca ningun indice unico.
- `invite_links.used_at` / `used_by`: quien lo gasto y cuando (su cuenta borrada: nulo),
  con un indice parcial para que borrar una cuenta no recorra la tabla.
- Los enlaces de grupo vivos de las partidas rapidas se anulan: ya no existen.

Columnas nulas (solo catalogo), un indice de una tabla pequena y un UPDATE de pocas filas:
van en la transaccion, y valen en modo offline (`--sql`).

Revision ID: c3e5a7b9d1f2
Revises: a9c1e3f5b7d8
Create Date: 2026-12-14

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c3e5a7b9d1f2"
down_revision = "a9c1e3f5b7d8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "invite_links",
        sa.Column("parent_target_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column("invite_links", sa.Column("used_at", sa.DateTime(), nullable=True))
    op.add_column("invite_links", sa.Column("used_by", sa.CHAR(36), nullable=True))
    op.create_foreign_key(
        "fk_invite_links_used_by",
        "invite_links",
        "users",
        ["used_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_invite_links_used_by",
        "invite_links",
        ["used_by"],
        postgresql_where=sa.text("used_by IS NOT NULL"),
    )
    # Los de grupo de las partidas rapidas, anulados (no hay personales todavia)
    op.execute(
        "UPDATE invite_links SET revoked_at = timezone('utc', now()) "
        "WHERE target_kind = 'QUICK_MATCH' AND revoked_at IS NULL"
    )


def downgrade() -> None:
    # Sin la columna, uno personal pareceria un enlace de grupo a una partida inexistente
    op.execute(
        "UPDATE invite_links SET revoked_at = timezone('utc', now()) "
        "WHERE parent_target_id IS NOT NULL AND revoked_at IS NULL"
    )
    op.drop_index("ix_invite_links_used_by", table_name="invite_links")
    op.drop_constraint("fk_invite_links_used_by", "invite_links", type_="foreignkey")
    op.drop_column("invite_links", "used_by")
    op.drop_column("invite_links", "used_at")
    op.drop_column("invite_links", "parent_target_id")
