"""quick match finished_at and reopened_at, to reopen a finished one

API #146 (ADR-065): el creador puede reabrir una partida rapida terminada durante
7 dias desde que la termino, 3 veces como mucho. `finished_at` guarda el ultimo fin (la
ventana), `reopened_at` la ultima reapertura (el plazo del cierre automatico cuenta desde
ahi) y `reopen_count` cuantas veces se reabrio (0 en todas las de antes, por defecto).

Las ya terminadas no guardaban cuando (decision 1 del dueño, 8 dic 2026): las que se
terminaron en la ultima semana —su `updated_at`, que escribio el fin o algo posterior
(tirarla, dejarla fuera de las estadisticas)— reciben la hora del despliegue, asi que
tienen 7 dias enteros desde hoy. Las demas se quedan a NULL: sin ventana, no se
reabren. Las que no estan terminadas, tambien a NULL.

Tres columnas: dos nulas y un contador no nulo con valor por defecto constante (solo
catalogo), sin indice, y un UPDATE sobre pocas filas: va en la transaccion, sin
CONCURRENTLY, y no lee nada, asi que vale en modo offline (`--sql`).

Revision ID: a9c1e3f5b7d2
Revises: d7f9b1c3e5a8
Create Date: 2026-12-08

"""

import sqlalchemy as sa
from alembic import op

revision = "a9c1e3f5b7d2"
down_revision = "d7f9b1c3e5a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("quick_matches", sa.Column("finished_at", sa.DateTime(), nullable=True))
    op.add_column("quick_matches", sa.Column("reopened_at", sa.DateTime(), nullable=True))
    op.add_column(
        "quick_matches",
        sa.Column("reopen_count", sa.Integer(), nullable=False, server_default="0"),
    )
    # Hora de la base, en UTC y sin zona, como las columnas
    op.execute(
        "UPDATE quick_matches SET finished_at = timezone('UTC', now()) "
        "WHERE status = 'COMPLETED' "
        "AND updated_at >= timezone('UTC', now()) - interval '7 days'"
    )


def downgrade() -> None:
    op.drop_column("quick_matches", "reopen_count")
    op.drop_column("quick_matches", "reopened_at")
    op.drop_column("quick_matches", "finished_at")
