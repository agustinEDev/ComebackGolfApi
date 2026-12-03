"""apple email relay disabled

Los avisos de servidor a servidor de Apple (ADR-062):

- `user_oauth_accounts.email_relay_disabled_at`: desde cuándo el usuario tiene desactivado
  en Apple el reenvío de su correo de reenvío (aviso `email-disabled`); NULL cuando lo
  reenvía (`email-enabled`), y en Google.

Compatibilidad: aditiva. La release anterior no lee ni escribe la columna; sus INSERT
dejan NULL.

Downgrade: borra la columna (se pierde qué reenvíos estaban desactivados; el siguiente
aviso de Apple lo vuelve a decir).

Revision ID: b8e4f2a6c9d1
Revises: a7d3e9f1c5b2
Create Date: 2026-12-03

"""

import sqlalchemy as sa

from alembic import op

revision = "b8e4f2a6c9d1"
down_revision = "a7d3e9f1c5b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ADD COLUMN NULL sin valor por defecto: solo el catálogo. Mejor fallar a los 5 s que
    # dejar los inicios de sesión en cola detrás del bloqueo. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "user_oauth_accounts",
        sa.Column("email_relay_disabled_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_oauth_accounts", "email_relay_disabled_at")
