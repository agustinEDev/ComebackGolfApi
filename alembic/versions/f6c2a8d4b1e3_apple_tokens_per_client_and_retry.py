"""apple tokens per client and revocation retry

Iniciar sesión con Apple (ADR-060), segunda parte:

- `user_oauth_accounts.otro_refresh_token_cifrado` y `otro_client_id`: el último token del
  OTRO cliente de Apple (la web con el Services ID y la app de iOS con el bundle id). Antes
  un inicio de sesión desde el otro cliente pisaba el guardado y ese ya no se revocaba
  nunca. NULL en Google y mientras solo se use un cliente.
- `apple_revocations_pending.next_attempt_at`: cuándo toca el siguiente intento del
  reintento periódico (esperas crecientes); NULL: ya.

Compatibilidad: aditiva. La release anterior no lee ni escribe lo nuevo; sus INSERT dejan
NULL (las revocaciones que encole se intentan en la primera vuelta).

Downgrade: borra las tres columnas, con los tokens del otro cliente que hubiera (ya no se
podrían revocar desde la API).

Revision ID: f6c2a8d4b1e3
Revises: e3a9c7b5d1f2
Create Date: 2026-12-03

"""

import sqlalchemy as sa

from alembic import op

revision = "f6c2a8d4b1e3"
down_revision = "e3a9c7b5d1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ADD COLUMN NULL sin valor por defecto: solo el catálogo. Mejor fallar a los 5 s que
    # dejar los inicios de sesión en cola detrás del bloqueo. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "user_oauth_accounts", sa.Column("otro_refresh_token_cifrado", sa.Text(), nullable=True)
    )
    op.add_column(
        "user_oauth_accounts", sa.Column("otro_client_id", sa.String(255), nullable=True)
    )
    op.add_column(
        "apple_revocations_pending", sa.Column("next_attempt_at", sa.DateTime(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("apple_revocations_pending", "next_attempt_at")
    op.drop_column("user_oauth_accounts", "otro_client_id")
    op.drop_column("user_oauth_accounts", "otro_refresh_token_cifrado")
