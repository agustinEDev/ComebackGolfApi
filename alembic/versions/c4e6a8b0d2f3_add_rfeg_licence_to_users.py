"""users: the federation record the player confirmed (rfeg_licence) and its notice (rfeg_notice)

Decidido con Agustin el 23 dic 2026: a quien la RFEG tiene con otro nombre (un
segundo nombre de mas, un apellido con guion) se le ensenan las fichas
compatibles y dice cual es la suya. Se guarda su licencia, y desde entonces el
handicap se consulta por ella y no por el nombre.

`rfeg_notice` es el aviso fijo «Confirma tu ficha federativa»: PENDING cuando la
RFEG no le encuentra, NOT_FEDERATED cuando el dice que no esta federado, y nada
en los demas casos. Nace vacia: a nadie se le enciende hasta su siguiente consulta.

Dos columnas nulas y sin valor por defecto: PostgreSQL las anade sin reescribir la
tabla. Sin indice unico (la misma licencia puede estar en dos cuentas) ni de
busqueda (nunca se busca una cuenta por su licencia). Solo SQL plano: cabe en el
guion del modo offline.

Volver atras pierde las fichas confirmadas: cada jugador tendria que confirmar
la suya otra vez.

Revision ID: c4e6a8b0d2f3
Revises: a7c9e1f3b5d8
Create Date: 2026-12-23

"""

import sqlalchemy as sa
from alembic import op

revision = "c4e6a8b0d2f3"
down_revision = "a7c9e1f3b5d8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Si una transaccion larga tuviera bloqueada `users`, mejor fallar a los 5 s
    # que dejar la app esperando detras. SET LOCAL: solo vale en esta transaccion
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "users",
        sa.Column(
            "rfeg_licence",
            sa.String(20),
            nullable=True,
            comment="Licencia de la ficha federativa que el jugador confirmo como suya",
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "rfeg_notice",
            sa.String(20),
            nullable=True,
            comment="Aviso de la ficha federativa: PENDING, NOT_FEDERATED o nada",
        ),
    )
    op.create_check_constraint(
        "ck_users_rfeg_notice", "users", "rfeg_notice IN ('PENDING', 'NOT_FEDERATED')"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("ck_users_rfeg_notice", "users", type_="check")
    op.drop_column("users", "rfeg_notice")
    op.drop_column("users", "rfeg_licence")
