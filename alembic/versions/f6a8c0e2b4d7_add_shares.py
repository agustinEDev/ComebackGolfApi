"""shares: the snapshots shared by WhatsApp, with their image and /c/ link

ADR-068: compartir una clasificacion guarda una instantanea inmutable (JSONB, con su
version dentro) y, del enlace, solo su huella SHA-256 (`fingerprint`, unica): quien lee la
base no saca ningun enlace. `player_ids` guarda las cuentas que salen en la imagen, en el
orden de sus nombres ('' sin cuenta), con su indice GIN. El destino no lleva clave ajena:
torneo, franja o partido, tablas distintas.

Borrar una cuenta la anonimiza y no borra su fila de `users`, asi que el ON DELETE CASCADE
de `shared_by` no salta: lo hace el borrador de la cuenta (ADR-059), en su transaccion, que
borra sus compartidos y pone «Jugador» en los de otros donde sale.

Una tabla nueva y vacia con sus indices: va en la transaccion, sin CONCURRENTLY, y vale en
modo offline (`--sql`). La version anterior no la conoce ni la lee durante el despliegue.

Volver atras: se borra la tabla; cada enlace /c/ ya enviado pasa a la pagina generica.

Revision ID: f6a8c0e2b4d7
Revises: e5b7d9f1a3c6
Create Date: 2026-12-16

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f6a8c0e2b4d7"
down_revision = "e5b7d9f1a3c6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shares",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fingerprint", sa.CHAR(64), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("scope", sa.String(20), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("shared_by", sa.CHAR(36), nullable=False),
        sa.Column("theme", sa.String(5), nullable=False),
        sa.Column("language", sa.String(2), nullable=False),
        sa.Column("time_zone", sa.String(64), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=True),
        sa.Column(
            "player_ids",
            postgresql.ARRAY(sa.String(36)),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("gone_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fingerprint", name="uq_shares_fingerprint"),
        sa.ForeignKeyConstraint(["shared_by"], ["users.id"], ondelete="CASCADE"),
        sa.CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="ck_shares_fingerprint"),
        sa.CheckConstraint("kind IN ('STANDINGS')", name="ck_shares_kind"),
        sa.CheckConstraint("scope IN ('OVERALL', 'ROUND', 'RYDER_MATCH')", name="ck_shares_scope"),
        sa.CheckConstraint("theme IN ('light', 'dark')", name="ck_shares_theme"),
        sa.CheckConstraint("language IN ('es', 'en')", name="ck_shares_language"),
        # El tope de la instantanea (8 KB en compacto): con margen para los espacios de jsonb
        sa.CheckConstraint(
            "snapshot IS NULL OR octet_length(snapshot::text) <= 16384",
            name="ck_shares_snapshot_size",
        ),
        # Vacia exactamente cuando el destino ya no existe
        sa.CheckConstraint(
            "(snapshot IS NULL) = (gone_at IS NOT NULL)", name="ck_shares_snapshot_gone"
        ),
    )
    # El presupuesto: los de una cuenta en las ultimas 24 h (y la cascada desde la cuenta)
    op.create_index("ix_shares_shared_by_created_at", "shares", ["shared_by", "created_at"])
    # Los de un destino que desaparece
    op.create_index("ix_shares_scope_target", "shares", ["scope", "target_id"])
    # Las instantaneas donde sale una cuenta que se borra
    op.create_index("ix_shares_player_ids", "shares", ["player_ids"], postgresql_using="gin")


def downgrade() -> None:
    op.drop_index("ix_shares_player_ids", table_name="shares")
    op.drop_index("ix_shares_scope_target", table_name="shares")
    op.drop_index("ix_shares_shared_by_created_at", table_name="shares")
    op.drop_table("shares")
