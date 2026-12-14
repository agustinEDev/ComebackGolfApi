"""index on enrollments.joined_via_link_id

ADR-066: `enrollments.joined_via_link_id` tiene clave ajena a `invite_links` con ON DELETE
SET NULL; sin índice, borrar un enlace (la cascada al borrar la fila de su creador)
recorre `enrollments` entera para ponerla a NULL. Parcial (solo las que entraron por un
enlace): casi todas son NULL.

CONCURRENTLY para no bloquear escrituras, como en d5a9b3e7f2c4: fuera de la transacción
(`autocommit_block`), mirando antes `indisvalid` para no dar por bueno uno roto; en modo
offline (`--sql`) se emite el DROP siempre.

Revision ID: e6b8d0f2a4c6
Revises: b2d4f6a8c0e1
Create Date: 2026-12-10

"""

import sqlalchemy as sa
from alembic import op

revision = "e6b8d0f2a4c6"
down_revision = "b2d4f6a8c0e1"
branch_labels = None
depends_on = None

NOMBRE = "ix_enrollments_joined_via_link_id"

_ES_INVALIDO = sa.text(
    """
    SELECT 1
    FROM pg_class c
    JOIN pg_index i ON i.indexrelid = c.oid
    WHERE c.relname = :name AND NOT i.indisvalid
    """
)


def upgrade() -> None:
    context = op.get_context()
    invalido = (
        True
        if context.as_sql
        else bool(op.get_bind().execute(_ES_INVALIDO, {"name": NOMBRE}).scalar())
    )
    with context.autocommit_block():
        if invalido:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {NOMBRE}")
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {NOMBRE} "
            "ON enrollments (joined_via_link_id) WHERE joined_via_link_id IS NOT NULL"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {NOMBRE}")
