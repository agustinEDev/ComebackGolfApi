"""personal invite links: one per reserved slot, single use

ADR-067 (Agustin, 14 dic 2026): la partida rapida deja el enlace de grupo y cada invitado
por WhatsApp tiene su enlace personal, de un solo uso.

- `invite_links.personal_for`: el hueco para el que es (nulo: uno de grupo).
- `invite_links.used_at` / `used_by`: quien lo gasto y cuando (su cuenta borrada: nulo),
  con un indice parcial para que borrar una cuenta no recorra la tabla.
- El indice unico de uno vivo por destino pasa a valer solo para los de grupo, y otro
  deja uno personal vivo por hueco.
- Los enlaces de grupo vivos de las partidas rapidas se anulan: ya no existen.

La tabla es pequena: los indices se rehacen dentro de la transaccion. Vale en modo
offline (`--sql`).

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

_GRUPO_VIVO = "revoked_at IS NULL AND personal_for IS NULL"
_PERSONAL_VIVO = "revoked_at IS NULL AND personal_for IS NOT NULL"


def upgrade() -> None:
    op.add_column(
        "invite_links",
        sa.Column("personal_for", postgresql.UUID(as_uuid=True), nullable=True),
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
    op.drop_index("uq_invite_links_live_target", table_name="invite_links")
    op.create_index(
        "uq_invite_links_live_target",
        "invite_links",
        ["target_kind", "target_id"],
        unique=True,
        postgresql_where=sa.text(_GRUPO_VIVO),
    )
    op.create_index(
        "uq_invite_links_live_personal",
        "invite_links",
        ["target_kind", "target_id", "personal_for"],
        unique=True,
        postgresql_where=sa.text(_PERSONAL_VIVO),
    )


def downgrade() -> None:
    op.drop_index("uq_invite_links_live_personal", table_name="invite_links")
    # Sin la columna, un personal vivo chocaria con el de grupo de su partida
    op.execute(
        "UPDATE invite_links SET revoked_at = timezone('utc', now()) "
        "WHERE personal_for IS NOT NULL AND revoked_at IS NULL"
    )
    op.drop_index("uq_invite_links_live_target", table_name="invite_links")
    op.create_index(
        "uq_invite_links_live_target",
        "invite_links",
        ["target_kind", "target_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.drop_index("ix_invite_links_used_by", table_name="invite_links")
    op.drop_constraint("fk_invite_links_used_by", "invite_links", type_="foreignkey")
    op.drop_column("invite_links", "used_by")
    op.drop_column("invite_links", "used_at")
    op.drop_column("invite_links", "personal_for")
