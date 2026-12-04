"""
Las invitaciones que caducan solas, ya avisadas al móvil, en Postgres (ADR-063).

La tabla `invitation_expiry_notices`: una fila por invitación y caducidad, con clave
primaria compuesta. Apuntarlas es un INSERT ... SELECT ... ON CONFLICT DO NOTHING: de dos
procesos (o dos vueltas tras un reinicio) solo uno apunta cada una, y solo ese avisa.
Cuelga de `invitations` en cascada: una invitación borrada se lleva sus marcas.
"""

from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Table, delete, exists, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.competition.application.ports.invitaciones_caducadas_port import (
    IInvitacionesCaducadas,
    InvitadoQueCaduca,
)
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.competition.infrastructure.persistence.sqlalchemy.mappers import (
    InvitationIdDecorator,
    invitations_table,
)
from src.shared.infrastructure.persistence.filas_afectadas import filas_afectadas
from src.shared.infrastructure.persistence.sqlalchemy.base import metadata

invitation_expiry_notices_table = Table(
    "invitation_expiry_notices",
    metadata,
    Column(
        "invitation_id",
        InvitationIdDecorator,
        ForeignKey("invitations.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # La caducidad avisada, en UTC y sin zona: si la invitación vuelve a tener plazo, la
    # nueva es otra
    Column("expires_at", DateTime, primary_key=True),
    Column("notified_at", DateTime, nullable=False),
)


class SQLAlchemyInvitacionesCaducadas(IInvitacionesCaducadas):
    """Sobre la sesión (y la transacción) abierta."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def marca_las_caducadas(
        self, desde: datetime, hasta: datetime, ahora: datetime, limite: int
    ) -> list[InvitadoQueCaduca]:
        inv = invitations_table.c
        marcas = invitation_expiry_notices_table.c
        ya_avisada = exists().where(
            marcas.invitation_id == inv.id, marcas.expires_at == inv.expires_at
        )
        # Las pendientes que caducaron en la ventana y no se avisaron (por `expires_at`,
        # con su índice); las ya apuntadas no ocupan la tanda
        caducadas = (
            select(inv.id, inv.expires_at, literal(ahora, DateTime))
            .where(
                inv.status == InvitationStatus.PENDING,
                inv.expires_at > desde,
                inv.expires_at <= hasta,
                ~ya_avisada,
            )
            .order_by(inv.expires_at, inv.id)
            .limit(limite)
        )
        alta = (
            insert(invitation_expiry_notices_table)
            .from_select(["invitation_id", "expires_at", "notified_at"], caducadas)
            .on_conflict_do_nothing()
            .returning(marcas.invitation_id)
        )
        apuntadas = list((await self._session.scalars(alta)).all())
        if not apuntadas:
            return []
        filas = await self._session.execute(
            select(inv.invitee_user_id, inv.invitee_email).where(inv.id.in_(apuntadas))
        )
        return [InvitadoQueCaduca(f.invitee_user_id, f.invitee_email) for f in filas]

    async def purga(self, antes: datetime) -> int:
        resultado = await self._session.execute(
            delete(invitation_expiry_notices_table)
            .where(invitation_expiry_notices_table.c.notified_at < antes)
            .execution_options(synchronize_session=False)
        )
        return filas_afectadas(resultado) or 0
