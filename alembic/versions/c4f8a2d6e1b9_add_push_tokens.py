"""add push tokens

El token de avisos de cada dispositivo (ADR-063): la tabla `push_tokens`, una fila por
fila de `user_devices` como mucho (la clave primaria es el dispositivo), con la
plataforma (`IOS`/`ANDROID`), el token (único, hasta 1024 caracteres: el índice único no admite claves mayores de ~2700 bytes) y, en iOS, el
entorno de APNs. Borrar el dispositivo se lleva su token (ON DELETE CASCADE).

Compatibilidad: aditiva. La release anterior no conoce la tabla: no la lee ni la
escribe, y sus borrados de dispositivos la vacían en cascada sin saberlo.

Downgrade: borra la tabla con los tokens guardados (las apps los vuelven a mandar).

Revision ID: c4f8a2d6e1b9
Revises: b8e4f2a6c9d1
Create Date: 2026-12-03

"""

import sqlalchemy as sa

from alembic import op

revision = "c4f8a2d6e1b9"
down_revision = "b8e4f2a6c9d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Una tabla nueva: solo la clave ajena toca `user_devices` (un bloqueo breve). Mejor
    # fallar a los 5 s que dejar los inicios de sesión en cola. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "push_tokens",
        sa.Column("device_id", sa.String(36), nullable=False),
        sa.Column("platform", sa.String(10), nullable=False),
        sa.Column("token", sa.String(1024), nullable=False),
        sa.Column("apns_environment", sa.String(10), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("device_id"),
        sa.ForeignKeyConstraint(["device_id"], ["user_devices.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("token", name="push_tokens_token_key"),
        sa.CheckConstraint("platform IN ('IOS', 'ANDROID')", name="ck_push_tokens_platform"),
        sa.CheckConstraint(
            "(platform = 'IOS' AND apns_environment IS NOT NULL"
        " AND apns_environment IN ('production', 'sandbox'))"
            " OR (platform = 'ANDROID' AND apns_environment IS NULL)",
            name="ck_push_tokens_apns_environment",
        ),
    )


def downgrade() -> None:
    op.drop_table("push_tokens")
