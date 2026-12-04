"""add user language and time zone

Las preferencias de la cuenta (ADR-064): en `users`, `language` («es» o «en», el de la
web al darse de alta o el que elija) y `time_zone` (un nombre IANA de 64 como mucho, el
de las horas de silencio de los avisos al móvil). Las dos admiten NULL: las cuentas de
antes no tienen, y los avisos siguen con el idioma del país y la hora de Madrid.

Compatibilidad: aditiva. Dos columnas que admiten NULL y sin valor por defecto: Postgres
solo cambia el catálogo, sin reescribir la tabla, y la release anterior no las lee.

Downgrade: borra las dos columnas (se pierden las preferencias guardadas).

Revision ID: a9c3e5f7b2d4
Revises: e7b1c3d5f9a2
Create Date: 2026-12-04

"""

import sqlalchemy as sa

from alembic import op

revision = "a9c3e5f7b2d4"
down_revision = "e7b1c3d5f9a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Un ALTER TABLE de `users` pide un bloqueo exclusivo, aunque sea breve: mejor fallar a
    # los 5 s que dejar las peticiones en cola detrás. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("users", sa.Column("language", sa.String(2), nullable=True))
    op.add_column("users", sa.Column("time_zone", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "time_zone")
    op.drop_column("users", "language")
