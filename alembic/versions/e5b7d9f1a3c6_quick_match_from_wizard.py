"""quick match from_wizard: the pending match the wizard saved to invite by WhatsApp

ADR-067 (15 dic 2026): el asistente de la partida rapida guarda la partida sin empezar al
abrir «Añadir por WhatsApp», con sitios preparados y sus enlaces. `from_wizard` la marca:
no sale en «Mis partidas» hasta empezar y, abandonada, se borra a las 24 h con sus enlaces.
Las pendientes de antes (y las creadas por otra via) no la llevan: siguen cancelandose a
los 7 dias.

Una columna no nula con valor por defecto constante (solo catalogo), sin indice: va en la
transaccion y vale en modo offline (`--sql`). La version anterior, durante el despliegue,
no la conoce y la deja a `false`.

Volver atras: las pendientes del asistente y cualquier partida con un sitio preparado
(tambien cancelada) se borran, se anulan los enlaces personales de sus huecos y se olvidan
los avisos al creador de quien entro con ellos. Pueden llevar sitios preparados sin nombre, que la version anterior no sabe
leer (un invitado sin nombre); se iban a borrar a las 24 h de todos modos.

Revision ID: e5b7d9f1a3c6
Revises: d4a6c8e0b2f4
Create Date: 2026-12-15

"""

import sqlalchemy as sa
from alembic import op

revision = "e5b7d9f1a3c6"
down_revision = "d4a6c8e0b2f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "quick_matches",
        sa.Column("from_wizard", sa.Boolean(), nullable=False, server_default="false"),
    )


# Las que la versión anterior no sabe leer o no debe ver: la del asistente sin empezar, y
# cualquiera con un sitio preparado (sin nombre ni barra), también una cancelada. Un solo
# trato para las tres cosas: borrarlas, anular sus enlaces y olvidar sus avisos
_ILEGIBLES = (
    "SELECT id FROM quick_matches WHERE (from_wizard AND status = 'PENDING') "
    "OR participants @> '[{\"prepared\": true}]'::jsonb"
)


def downgrade() -> None:
    # Los avisos al creador de quien entró con su enlace en ellas: abrirían una que no existe
    op.execute(
        "DELETE FROM activity_events WHERE type = 'INVITE_LINK_SLOT_CLAIMED' "
        f"AND payload->>'quick_match_id' IN (SELECT id::text FROM ({_ILEGIBLES}) AS i)"
    )
    op.execute(
        "UPDATE invite_links SET revoked_at = timezone('UTC', now()) "
        f"WHERE revoked_at IS NULL AND parent_target_id IN ({_ILEGIBLES})"
    )
    op.execute(f"DELETE FROM quick_matches WHERE id IN ({_ILEGIBLES})")
    op.drop_column("quick_matches", "from_wizard")
