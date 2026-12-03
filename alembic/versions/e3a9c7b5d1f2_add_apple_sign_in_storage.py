"""add Apple sign-in storage

Iniciar sesión con Apple (ADR-060). Tres columnas en `user_oauth_accounts`, todas
NULL-ables (las filas de Google se quedan con NULL):

- `refresh_token_cifrado`: el refresh token de Apple, cifrado con AES-GCM
  (APPLE_TOKEN_KEY). Hace falta para revocarlo al desvincular o borrar la cuenta.
- `client_id`: el Services ID (web) o el bundle id (app de iOS) con el que se canjeó:
  Apple solo revoca con el mismo.
- `is_private_email`: el correo es de reenvío de Apple (privaterelay.appleid.com).

Y la tabla `apple_revocations_pending`: los tokens que no se pudieron revocar (Apple no
respondió), cifrados, para reintentarlo (decidido el 2 dic 2026). Sin clave ajena a
`users`: la fila tiene que sobrevivir a la cuenta borrada.

Compatibilidad: aditiva. La release anterior no lee ni escribe lo nuevo; sus INSERT en
`user_oauth_accounts` dejan NULL en las tres columnas.

Downgrade: borra la tabla y las columnas, con los tokens que tuvieran (ya no se podrían
revocar desde la API).

Revision ID: e3a9c7b5d1f2
Revises: d9f3b7a5c2e1
Create Date: 2026-12-02

"""

import sqlalchemy as sa

from alembic import op

revision = "e3a9c7b5d1f2"
down_revision = "d9f3b7a5c2e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ADD COLUMN NULL sin valor por defecto: solo el catálogo, sin reescribir la tabla.
    # Aun así toma un ACCESS EXCLUSIVE un instante: mejor fallar a los 5 s que dejar los
    # inicios de sesión con Google en cola detrás. SET LOCAL: solo en esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "user_oauth_accounts", sa.Column("refresh_token_cifrado", sa.Text(), nullable=True)
    )
    op.add_column("user_oauth_accounts", sa.Column("client_id", sa.String(255), nullable=True))
    op.add_column(
        "user_oauth_accounts", sa.Column("is_private_email", sa.Boolean(), nullable=True)
    )
    op.create_table(
        "apple_revocations_pending",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_cifrado", sa.Text(), nullable=False),
        sa.Column("client_id", sa.String(255), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("apple_revocations_pending")
    op.drop_column("user_oauth_accounts", "is_private_email")
    op.drop_column("user_oauth_accounts", "client_id")
    op.drop_column("user_oauth_accounts", "refresh_token_cifrado")
