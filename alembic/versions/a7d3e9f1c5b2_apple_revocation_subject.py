"""apple revocation subject

Iniciar sesión con Apple (ADR-060): `apple_revocations_pending.provider_user_id`, el `sub`
de Apple del token encolado. Antes de revocarlo se mira si ese `sub` se ha vuelto a
vincular a alguna cuenta: entonces no se revoca (cortaría la autorización del vínculo
nuevo) y la fila se quita. NULL en las filas de antes, que se revocan como hasta ahora.

Compatibilidad: aditiva. La release anterior no lee ni escribe la columna; sus INSERT la
dejan en NULL.

Downgrade: borra la columna.

Revision ID: a7d3e9f1c5b2
Revises: f6c2a8d4b1e3
Create Date: 2026-12-03

"""

import sqlalchemy as sa

from alembic import op

revision = "a7d3e9f1c5b2"
down_revision = "f6c2a8d4b1e3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ADD COLUMN NULL sin valor por defecto: solo el catálogo. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "apple_revocations_pending",
        sa.Column("provider_user_id", sa.String(255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("apple_revocations_pending", "provider_user_id")
