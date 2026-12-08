"""push outbox without user fk

La cola de avisos al móvil sin clave ajena a `users` (ADR-063, decisión del dueño del
5 dic 2026). Encolar en la transacción de una causa tomaba, por la clave ajena, FOR KEY
SHARE sobre la cuenta del destinatario después de que la causa bloqueara lo suyo (una
invitación FOR UPDATE). Borrar una cuenta la bloquea y después borra sus invitaciones
(ADR-059): las dos a la vez se esperaban en cruz. Sin la clave, encolar no toca `users`.
Las filas de una cuenta las borra su anonimización; las que aun así queden de una cuenta
sin tokens el envío las descarta y la purga se las lleva. El índice por usuario se queda.

Compatibilidad: aditiva en la práctica. La release anterior no depende de la clave (las
cuentas se anonimizan, nunca se borra la fila de `users`).

Downgrade: vuelve a crear la clave ajena en cascada.

Revision ID: d7f9b1c3e5a8
Revises: b6d8f0a2c4e7
Create Date: 2026-12-05

"""

from alembic import op

revision = "d7f9b1c3e5a8"
down_revision = "b6d8f0a2c4e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Quitar la clave pide un bloqueo breve de las dos tablas: mejor fallar a los 5 s que
    # dejar las peticiones en cola. SET LOCAL: esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("push_outbox_user_id_fkey", "push_outbox", type_="foreignkey")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_foreign_key(
        "push_outbox_user_id_fkey",
        "push_outbox",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
