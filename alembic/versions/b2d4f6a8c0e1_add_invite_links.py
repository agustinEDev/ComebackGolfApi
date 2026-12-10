"""invite links shared by WhatsApp, and who joined through them

ADR-066: el creador de un torneo o una partida rapida invita con un enlace. La tabla
`invite_links` guarda uno por destino (vivo como mucho uno: indice unico parcial sobre
los no anulados) y nada secreto: el token se recalcula con la clave del servidor. El
destino no lleva clave ajena (torneo o partida, tablas distintas).

`enrollments.joined_via_link_id`: el enlace por el que entro cada inscrito (nula en todas
las de antes), con su clave ajena a `invite_links` (ON DELETE SET NULL). En la partida
rapida el dato va en el JSONB de cada participante: sin migracion.

Una tabla nueva y vacia, y en `enrollments` una columna nula sin valor por defecto (solo
catalogo) con su clave ajena. Crear la clave ajena SI recorre `enrollments` para validarla
(todas las filas, con un bloqueo SHARE ROW EXCLUSIVE que para las escrituras mientras
dura), aunque todas sean NULL y no haya nada que comprobar: con el tamano de la tabla es
cosa de milisegundos. Va en la transaccion, sin CONCURRENTLY, y vale en modo offline
(`--sql`). El indice de la columna va aparte, concurrente (e6b8d0f2a4c6).

Revision ID: b2d4f6a8c0e1
Revises: c4f6a8b0d2e3
Create Date: 2026-12-10

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b2d4f6a8c0e1"
down_revision = "c4f6a8b0d2e3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "invite_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_kind", sa.String(20), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_by", sa.CHAR(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "target_kind IN ('COMPETITION', 'QUICK_MATCH')", name="ck_invite_links_target_kind"
        ),
    )
    # Uno vivo por destino
    op.create_index(
        "uq_invite_links_live_target",
        "invite_links",
        ["target_kind", "target_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    # La cascada desde la cuenta de su creador
    op.create_index("ix_invite_links_created_by", "invite_links", ["created_by"])

    op.add_column(
        "enrollments",
        sa.Column("joined_via_link_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_enrollments_joined_via_link_id",
        "enrollments",
        "invite_links",
        ["joined_via_link_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_enrollments_joined_via_link_id", "enrollments", type_="foreignkey")
    op.drop_column("enrollments", "joined_via_link_id")
    op.drop_index("ix_invite_links_created_by", table_name="invite_links")
    op.drop_index("uq_invite_links_live_target", table_name="invite_links")
    op.drop_table("invite_links")
