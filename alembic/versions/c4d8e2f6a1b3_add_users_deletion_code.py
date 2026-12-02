"""users: el código para borrar una cuenta sin contraseña, y la marca de anonimizada

Una cuenta solo de Google no tiene contraseña con la que confirmar que quiere borrarse
(1 dic 2026): se le manda un código de 6 cifras por correo. Se guarda su bcrypt, nunca
el código; vale 15 minutos y se anula al quinto fallo.

Y `anonymized_at`: cuándo se anonimizó la cuenta al borrarla (2 dic 2026). Una cuenta
borrada no se borra de la tabla: se queda como «Jugador eliminado», sin datos personales, para
que lo jugado con los demás siga en pie. La marca la distingue de una desactivada por el
administrador, y la que la lleva no se puede reactivar.

Compatibilidad: cuatro columnas nuevas, tres a NULL y el contador a 0 por defecto. En
Postgres, añadir una columna con un valor por defecto constante es un cambio de
metadatos, sin reescribir la tabla. La release anterior no las lee ni las escribe.

Downgrade: quita las cuatro. Un código pedido y sin usar se pierde: habrá que pedir otro.
Las cuentas anonimizadas siguen anonimizadas (sus datos ya no están) e inactivas, pero sin la
marca la release anterior las dejaría reactivar: antes de bajar, apuntar cuáles son
(`SELECT id FROM users WHERE anonymized_at IS NOT NULL`).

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
    op.add_column("users", sa.Column("anonymized_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "anonymized_at")
    op.drop_column("users", "deletion_code_attempts")
    op.drop_column("users", "deletion_code_expires_at")
    op.drop_column("users", "deletion_code_hash")
