"""shares: scorecards and profile stats (subject_id, new kinds and scopes)

ADR-068, segunda parte: ademas de las clasificaciones se comparten la tarjeta de un jugador
(de un partido de la Ryder, de una partida de stroke play o de una partida rapida) y las
estadisticas del perfil. `subject_id` dice de quien es la tarjeta: su cuenta, o su
participante en una partida rapida (un invitado no tiene cuenta). Las CHECK de `kind` y
`scope` admiten los valores nuevos.

Una columna nula sin valor por defecto (solo catalogo) y dos CHECK cambiadas en una tabla
pequena: va en la transaccion y vale en modo offline (`--sql`). La version anterior no lee
estas filas: un enlace a una tarjeta o a unas estadisticas daria su pagina generica.

Volver atras: se borran los compartidos de tipos nuevos (sus enlaces pasan a la pagina
generica), se quita la columna y vuelven las CHECK de antes.

Revision ID: a7c9e1f3b5d8
Revises: f6a8c0e2b4d7
Create Date: 2026-12-17

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a7c9e1f3b5d8"
down_revision = "f6a8c0e2b4d7"
branch_labels = None
depends_on = None

_TIPOS = "kind IN ('STANDINGS', 'SCORECARD', 'STATS')"
_ALCANCES = "scope IN ('OVERALL', 'ROUND', 'RYDER_MATCH', 'QUICK_MATCH', 'STROKE_GROUP', 'PROFILE')"
_TIPOS_DE_ANTES = "kind IN ('STANDINGS')"
_ALCANCES_DE_ANTES = "scope IN ('OVERALL', 'ROUND', 'RYDER_MATCH')"


def upgrade() -> None:
    op.add_column("shares", sa.Column("subject_id", postgresql.UUID(as_uuid=True), nullable=True))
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
    op.drop_column("shares", "subject_id")
