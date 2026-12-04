"""gin indexes on match players

Dos índices GIN (`jsonb_path_ops`) sobre `matches.team_a_players` y `team_b_players`: la
búsqueda «partidos en los que juego» es por contención (`@>`) en esos JSONB, y sin índice
recorre la tabla entera. La lanza el número del icono (ADR-063) en cada apertura de la
app, y ya la usaban el historial y las partidas compartidas.

CONCURRENTLY para no bloquear escrituras mientras se construyen, lo que obliga a salir de
la transacción de Alembic (`autocommit_block`). Como en 43bc18ca6df1: un CREATE INDEX
CONCURRENTLY que muere a medias deja el índice inválido, y un `IF NOT EXISTS` a secas lo
daría por bueno; por eso se mira `indisvalid` (fuera del bloque) y se borra el inválido
antes de crear. En modo offline (`alembic upgrade --sql`, el del CI) no hay conexión: se
emite el DROP siempre.

Compatibilidad: aditiva. Downgrade: borra los dos índices (concurrentemente).

Revision ID: d5a9b3e7f2c4
Revises: c4f8a2d6e1b9
Create Date: 2026-12-03

"""

import sqlalchemy as sa

from alembic import op

revision = "d5a9b3e7f2c4"
down_revision = "c4f8a2d6e1b9"
branch_labels = None
depends_on = None

INDICES = {
    "ix_matches_team_a_players_gin": "team_a_players",
    "ix_matches_team_b_players_gin": "team_b_players",
}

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
    invalidos = {
        nombre: True
        if context.as_sql
        else bool(op.get_bind().execute(_ES_INVALIDO, {"name": nombre}).scalar())
        for nombre in INDICES
    }
    with context.autocommit_block():
        for nombre, columna in INDICES.items():
            if invalidos[nombre]:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {nombre}")
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {nombre} "
                f"ON matches USING gin ({columna} jsonb_path_ops)"
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for nombre in INDICES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {nombre}")
