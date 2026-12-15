"""personal tournament invitations: a name and no email

ADR-067 (Agustin, 14 dic 2026): el organizador invita por WhatsApp a alguien solo con su
nombre; la invitacion viaja como enlace personal y se ata a quien entra con el.

- `invitations.invitee_email` pasa a admitir nulo (la personal no lleva correo).
- `invitations.invitee_name`: el nombre de la personal (nulo en las demas).
- Una invitacion lleva correo o nombre (CHECK, NOT VALID y luego VALIDATE: todas las de
  antes llevan correo).

Solo catalogo y una comprobacion de una tabla pequena: va en la transaccion, y vale en
modo offline (`--sql`). La version anterior, durante el despliegue, no crea personales.

Revision ID: d4a6c8e0b2f4
Revises: c3e5a7b9d1f2
Create Date: 2026-12-15

"""

import sqlalchemy as sa
from alembic import op

revision = "d4a6c8e0b2f4"
down_revision = "c3e5a7b9d1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invitations", sa.Column("invitee_name", sa.String(100), nullable=True))
    op.alter_column("invitations", "invitee_email", existing_type=sa.String(254), nullable=True)
    op.execute(
        "ALTER TABLE invitations ADD CONSTRAINT ck_invitations_email_or_name "
        "CHECK (invitee_email IS NOT NULL OR invitee_name IS NOT NULL) NOT VALID"
    )
    op.execute("ALTER TABLE invitations VALIDATE CONSTRAINT ck_invitations_email_or_name")


def downgrade() -> None:
    # Sin correo no caben en la tabla de antes: las personales se borran
    op.execute("DELETE FROM invitations WHERE invitee_email IS NULL")
    op.drop_constraint("ck_invitations_email_or_name", "invitations", type_="check")
    op.alter_column(
        "invitations", "invitee_email", existing_type=sa.String(254), nullable=False
    )
    op.drop_column("invitations", "invitee_name")
