"""add player_reports table

Las denuncias de un jugador por otro (1 dic 2026): una foto, un nombre, una
suplantación, acoso u otra cosa. Se guardan aquí y avisan al buzón de la app. Al
denunciado no se le dice nada.

Las dos claves ajenas son ON DELETE CASCADE: si se borra la cuenta de quien denuncia o
de quien es denunciado, sus denuncias se van con ella (no quedan datos de una cuenta
borrada). El índice (reporter_id, created_at) sirve las dos preguntas de cada denuncia:
cuántas ha hecho en 24 horas y si ya denunció a ese jugador. El de reported_id sirve el
borrado en cascada de la cuenta denunciada y las denuncias que recibe un jugador.

Compatibilidad: tabla nueva; la release anterior no la conoce.

Downgrade: borra la tabla, con las denuncias que tuviera.

Revision ID: d9f3b7a5c2e1
Revises: c4d8e2f6a1b3
Create Date: 2026-12-01

"""

import sqlalchemy as sa

from alembic import op

revision = "d9f3b7a5c2e1"
down_revision = "c4d8e2f6a1b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Las claves ajenas bloquean `users` un instante: mejor fallar a los 5 s que dejar los
    # inicios de sesión en cola detrás. SET LOCAL: solo en esta transacción
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "player_reports",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reporter_id", sa.CHAR(36), nullable=False),
        sa.Column("reported_id", sa.CHAR(36), nullable=False),
        sa.Column("reason", sa.String(30), nullable=False),
        sa.Column("details", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("notified", sa.Boolean(), nullable=False, server_default=sa.false()),
        # Si su aviso falló, cuándo: una fallida no calla a la siguiente del mismo al mismo
        sa.Column("notice_failed_at", sa.DateTime(), nullable=True),
        # Si no avisó a propósito (otra del mismo al mismo ya avisó o estaba avisando)
        sa.Column("notice_skipped", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.PrimaryKeyConstraint("id"),
        # Con nombre: la app los mira para saber qué cuenta falta al guardar una denuncia
        sa.ForeignKeyConstraint(
            ["reporter_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_player_reports_reporter_id_users",
        ),
        sa.ForeignKeyConstraint(
            ["reported_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_player_reports_reported_id_users",
        ),
    )
    op.create_index(
        "ix_player_reports_reporter_created",
        "player_reports",
        ["reporter_id", "created_at"],
    )
    op.create_index("ix_player_reports_reported_id", "player_reports", ["reported_id"])


def downgrade() -> None:
    op.drop_index("ix_player_reports_reported_id", table_name="player_reports")
    op.drop_index("ix_player_reports_reporter_created", table_name="player_reports")
    op.drop_table("player_reports")
