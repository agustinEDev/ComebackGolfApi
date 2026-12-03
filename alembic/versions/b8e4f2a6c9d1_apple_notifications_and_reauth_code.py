"""apple notifications and reauthentication code

Los avisos de servidor a servidor de Apple (ADR-062) y el código por correo de las cuentas
sin contraseña (ADR-061):

- `user_oauth_accounts.email_relay_disabled_at`: desde cuándo el usuario tiene desactivado
  en Apple el reenvío de su correo de reenvío; NULL cuando lo reenvía, y en Google.
- `user_oauth_accounts.email_relay_event_at`: la hora del último aviso de reenvío apuntado
  (uno anterior no cambia nada).
- `users.reauth_code_hash`, `reauth_code_expires_at`, `reauth_code_attempts`: el código
  para reautenticarse sin contraseña, en su propia casilla (su bcrypt, nunca el código).
- `users.apple_deletion_requested_at`: Apple avisó de que borró el Apple ID de una cuenta
  que solo entraba con él, y algo en juego la retiene: se borra sola cuando nada la retenga.

Compatibilidad: aditiva. La release anterior no lee ni escribe lo nuevo: sus INSERT dejan
NULL, y 0 en `reauth_code_attempts` (su valor por defecto en la base de datos; NOT NULL
con un valor constante en PostgreSQL 11+ es solo el catálogo).

Downgrade: borra las seis columnas (se pierden los códigos pedidos, de 10 minutos, los
borrados pendientes de Apple y qué reenvíos estaban desactivados).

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
    # Solo el catálogo. Mejor fallar a los 5 s que dejar las peticiones en cola detrás del
    # bloqueo. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "user_oauth_accounts",
        sa.Column("email_relay_disabled_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "user_oauth_accounts",
        sa.Column("email_relay_event_at", sa.DateTime(), nullable=True),
    )
    op.add_column("users", sa.Column("reauth_code_hash", sa.String(255), nullable=True))
    op.add_column("users", sa.Column("reauth_code_expires_at", sa.DateTime(), nullable=True))
    op.add_column(
        "users",
        sa.Column("reauth_code_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "users", sa.Column("apple_deletion_requested_at", sa.DateTime(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("users", "apple_deletion_requested_at")
    op.drop_column("users", "reauth_code_attempts")
    op.drop_column("users", "reauth_code_expires_at")
    op.drop_column("users", "reauth_code_hash")
    op.drop_column("user_oauth_accounts", "email_relay_event_at")
    op.drop_column("user_oauth_accounts", "email_relay_disabled_at")
