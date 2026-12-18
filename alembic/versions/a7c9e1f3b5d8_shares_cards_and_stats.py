"""shares: scorecards and profile stats (new kinds and scopes)

ADR-069, segunda parte: ademas de las clasificaciones se comparten la tarjeta de un jugador
(de un partido de la Ryder, de una partida de stroke play o de una partida rapida) y las
estadisticas del perfil. Las CHECK de `kind` y `scope` admiten los valores nuevos. De quien
es la tarjeta no se guarda en una columna: lo dicen la instantanea y sus `player_ids`.

Dos CHECK cambiadas en una tabla pequena: va en la transaccion y vale en modo offline
(`--sql`).

Volver atras EXIGE `downgrade`: la version anterior no sabe leer un tipo o un alcance nuevo
(su mapper falla al leer la fila: la pagina y el borrado de una cuenta con compartidos de
esos darian error). El `downgrade` borra los compartidos de tipos o alcances nuevos: las
tarjetas, las estadisticas y tambien las clasificaciones de partidas rapidas (`STANDINGS` /
`QUICK_MATCH`); sus enlaces pasan a la pagina generica. Vuelven las CHECK de antes. Desde esta version, un tipo o un alcance
que no conoce se lee como compartido sin destino, sin error.

Revision ID: a7c9e1f3b5d8
Revises: f6a8c0e2b4d7
Create Date: 2026-12-17

"""

from alembic import op

revision = "a7c9e1f3b5d8"
down_revision = "f6a8c0e2b4d7"
branch_labels = None
depends_on = None

_TIPOS = "kind IN ('STANDINGS', 'SCORECARD', 'STATS')"
_ALCANCES = "scope IN ('OVERALL', 'ROUND', 'RYDER_MATCH', 'QUICK_MATCH', 'STROKE_GROUP', 'PROFILE')"
_TIPOS_DE_ANTES = "kind IN ('STANDINGS')"
_ALCANCES_DE_ANTES = "scope IN ('OVERALL', 'ROUND', 'RYDER_MATCH')"


def upgrade() -> None:
    op.drop_constraint("ck_shares_kind", "shares", type_="check")
    op.create_check_constraint("ck_shares_kind", "shares", _TIPOS)
    op.drop_constraint("ck_shares_scope", "shares", type_="check")
    op.create_check_constraint("ck_shares_scope", "shares", _ALCANCES)


def downgrade() -> None:
    op.execute(f"DELETE FROM shares WHERE NOT ({_TIPOS_DE_ANTES}) OR NOT ({_ALCANCES_DE_ANTES})")
    op.drop_constraint("ck_shares_scope", "shares", type_="check")
    op.create_check_constraint("ck_shares_scope", "shares", _ALCANCES_DE_ANTES)
    op.drop_constraint("ck_shares_kind", "shares", type_="check")
    op.create_check_constraint("ck_shares_kind", "shares", _TIPOS_DE_ANTES)
