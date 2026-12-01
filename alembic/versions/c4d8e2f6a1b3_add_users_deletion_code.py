"""users: el código para borrar una cuenta sin contraseña

Una cuenta solo de Google no tiene contraseña con la que confirmar que quiere borrarse
(1 dic 2026): se le manda un código de 6 cifras por correo. Se guarda su bcrypt, nunca
el código; vale 15 minutos y se anula al quinto fallo.

Compatibilidad: tres columnas nuevas, dos a NULL y el contador a 0 por defecto. En
Postgres, añadir una columna con un valor por defecto constante es un cambio de
metadatos, sin reescribir la tabla. La release anterior no las lee ni las escribe.

Downgrade: quita las tres. Un código pedido y sin usar se pierde: habrá que pedir otro.

Revision ID: c4d8e2f6a1b3
Revises: b2f6d8a4c1e7
Create Date: 2026-12-01

"""

import sqlalchemy as sa

from alembic import op

revision = "c4d8e2f6a1b3"
down_revision = "b2f6d8a4c1e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Si una transacción larga tuviera `users` bloqueada, mejor fallar a los 5 s que
    # dejar los inicios de sesión en cola detrás del ALTER. SET LOCAL: solo aquí
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("users", sa.Column("deletion_code_hash", sa.String(255), nullable=True))
    op.add_column("users", sa.Column("deletion_code_expires_at", sa.DateTime(), nullable=True))
    op.add_column(
        "users",
        sa.Column("deletion_code_attempts", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("users", "deletion_code_attempts")
    op.drop_column("users", "deletion_code_expires_at")
    op.drop_column("users", "deletion_code_hash")
