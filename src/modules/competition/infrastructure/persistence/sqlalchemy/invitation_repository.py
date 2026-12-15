"""Invitation Repository - SQLAlchemy Implementation."""

from datetime import datetime
from typing import Any

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.repositories.invitation_repository_interface import (
    InvitationRepositoryInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitacion_pendiente import (
    InvitacionPendiente,
)
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.competition.infrastructure.persistence.sqlalchemy.mappers import (
    enrollments_table,
    invitations_table,
)
from src.modules.user.domain.value_objects.user_id import UserId


def _para_quien(user_id: UserId, email: str | None) -> ColumnElement[bool]:
    """A su usuario o al correo al que se mandó antes de su alta (sin mayúsculas ni espacios)."""
    tabla = invitations_table.c
    para_quien = tabla.invitee_user_id == user_id
    if email and email.strip():
        para_quien = or_(para_quien, tabla.invitee_email == email.strip().lower())
    return para_quien


def suya_y_aceptable(user_id: UserId, email: str | None, now: datetime) -> ColumnElement[bool]:
    """
    Las que aún puede aceptar: PENDING, sin caducar en `now` y sin una baja posterior.
    Pública: la usa también el número del icono (ADR-063), con la misma regla.
    """
    tabla = invitations_table.c
    return and_(
        _para_quien(user_id, email),
        tabla.status == InvitationStatus.PENDING,
        tabla.expires_at > now,
        _sin_baja_posterior(user_id),
    )


def _sin_baja_posterior(quien: UserId | ColumnElement[Any]) -> ColumnElement[bool]:
    """
    Que el organizador no le quitara ni rechazara después de mandarla (`removed_at`): una
    de antes ya no se puede aceptar (ADR-066). Para las que quedaron de antes de retirarlas
    al quitar, sin migración. `quien`, el usuario que mira o la columna de su cuenta.
    """
    inscripcion = enrollments_table.c
    return ~exists().where(
        inscripcion.competition_id == invitations_table.c.competition_id,
        inscripcion.user_id == quien,
        inscripcion.removed_at >= invitations_table.c.created_at,
    )


def _suya_y_viva(user_id: UserId, email: str | None, now: datetime) -> ColumnElement[bool]:
    """
    Las vivas: PENDING sin caducar en `now`, o en espera (ON_HOLD) de que se
    reabra la inscripción, que esperando no caduca (15 nov 2026). Sin las anteriores a
    una baja suya (ADR-066): no le abren el torneo ni cuentan para lo que ve.
    """
    tabla = invitations_table.c
    return and_(
        _para_quien(user_id, email),
        or_(
            and_(tabla.status == InvitationStatus.PENDING, tabla.expires_at > now),
            tabla.status == InvitationStatus.ON_HOLD,
        ),
        _sin_baja_posterior(user_id),
    )


class SQLAlchemyInvitationRepository(InvitationRepositoryInterface):
    """Implementacion asincrona del repositorio de invitaciones con SQLAlchemy."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, invitation: Invitation) -> None:
        self._session.add(invitation)

    async def update(self, invitation: Invitation) -> None:
        self._session.add(invitation)

    async def find_by_id(self, invitation_id: InvitationId) -> Invitation | None:
        return await self._session.get(Invitation, invitation_id)

    async def find_by_id_for_update(self, invitation_id: InvitationId) -> Invitation | None:
        # `populate_existing`: sin el, SQLAlchemy devuelve el objeto que la sesion
        # ya tenia, con el estado de antes del bloqueo (mismo patron que las
        # competiciones, BE #375)
        stmt = (
            select(Invitation)
            .where(Invitation._id == invitation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def find_by_competition(
        self,
        competition_id: CompetitionId,
        status: InvitationStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Invitation]:
        conditions = [Invitation._competition_id == competition_id]
        if status is not None:
            conditions.append(Invitation._status == status)

        stmt = (
            select(Invitation)
            .where(and_(*conditions))
            .order_by(Invitation._created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_by_invitee_email(
        self,
        email: str,
        status: InvitationStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Invitation]:
        conditions = [Invitation._invitee_email == email.strip().lower()]
        if status is not None:
            conditions.append(Invitation._status == status)

        stmt = (
            select(Invitation)
            .where(and_(*conditions))
            .order_by(Invitation._created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_by_invitee_user_id(
        self,
        user_id: UserId,
        status: InvitationStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Invitation]:
        conditions = [Invitation._invitee_user_id == user_id]
        if status is not None:
            conditions.append(Invitation._status == status)

        stmt = (
            select(Invitation)
            .where(and_(*conditions))
            .order_by(Invitation._created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_acceptable_ids(
        self, invitation_ids: list[InvitationId], now: datetime
    ) -> set[InvitationId]:
        """Solo el id: sin cargar las invitaciones."""
        if not invitation_ids:
            return set()
        tabla = invitations_table.c
        stmt = select(tabla.id).where(
            tabla.id.in_(invitation_ids),
            tabla.status == InvitationStatus.PENDING,
            tabla.expires_at > now,
            # Las de antes de una baja, tampoco (ADR-066). Por su cuenta: el aviso de
            # Actividad solo existe si la tenía al invitarle
            _sin_baja_posterior(tabla.invitee_user_id),
        )
        result = await self._session.execute(stmt)
        return set(result.scalars().all())

    async def competiciones_con_invitacion_pendiente(
        self, user_id: UserId, email: str | None, now: datetime
    ) -> set[CompetitionId]:
        """Solo el id de la competición: sin cargar las invitaciones."""
        stmt = select(invitations_table.c.competition_id).where(_suya_y_viva(user_id, email, now))
        result = await self._session.execute(stmt)
        return set(result.scalars().all())

    async def tiene_invitacion_viva(
        self, user_id: UserId, email: str | None, competition_id: CompetitionId, now: datetime
    ) -> bool:
        """Una consulta por esa competición: si existe una suya y viva."""
        stmt = select(
            exists().where(
                _suya_y_viva(user_id, email, now),
                invitations_table.c.competition_id == competition_id,
            )
        )
        return bool((await self._session.execute(stmt)).scalar())

    async def pendiente_de(
        self, user_id: UserId, email: str | None, competition_id: CompetitionId, now: datetime
    ) -> InvitacionPendiente | None:
        """Su invitación aún aceptable a esa competición, la más reciente: id y fechas."""
        tabla = invitations_table.c
        stmt = (
            select(tabla.id, tabla.expires_at, tabla.created_at)
            .where(suya_y_aceptable(user_id, email, now), tabla.competition_id == competition_id)
            .order_by(tabla.created_at.desc())
            .limit(1)
        )
        fila = (await self._session.execute(stmt)).first()
        # El decorador de la columna ya da un InvitationId
        return InvitacionPendiente(fila.id, fila.expires_at, fila.created_at) if fila else None

    async def la_ultima_esta_retirada(
        self, user_id: UserId, email: str | None, competition_id: CompetitionId
    ) -> bool:
        tabla = invitations_table.c
        stmt = (
            select(tabla.status)
            .where(_para_quien(user_id, email), tabla.competition_id == competition_id)
            .order_by(tabla.created_at.desc())
            .limit(1)
        )
        estado = (await self._session.execute(stmt)).scalar()
        return estado == InvitationStatus.CANCELLED.value

    async def abiertas_de_para_actualizar(
        self, user_id: UserId, email: str | None, competition_id: CompetitionId
    ) -> list[Invitation]:
        tabla = invitations_table.c
        stmt = (
            select(Invitation)
            .where(
                _para_quien(user_id, email),
                tabla.competition_id == competition_id,
                tabla.status.in_([InvitationStatus.PENDING, InvitationStatus.ON_HOLD]),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def find_pending_by_competition(self, competition_id: CompetitionId) -> list[Invitation]:
        stmt = select(Invitation).where(
            and_(
                Invitation._competition_id == competition_id,
                Invitation._status == InvitationStatus.PENDING,
            )
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_by_competition_and_status_for_update(
        self, competition_id: CompetitionId, status: InvitationStatus
    ) -> list[Invitation]:
        stmt = (
            select(Invitation)
            .where(
                and_(
                    Invitation._competition_id == competition_id,
                    Invitation._status == status,
                )
            )
            .with_for_update()
            # Releídas: sin esto la sesión devuelve el objeto de antes del bloqueo
            # (como `find_by_id_for_update`, BE #375)
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def find_by_email_competition_and_status(
        self, email: str, competition_id: CompetitionId, status: InvitationStatus
    ) -> Invitation | None:
        stmt = select(Invitation).where(
            and_(
                Invitation._invitee_email == email.strip().lower(),
                Invitation._competition_id == competition_id,
                Invitation._status == status,
            )
        )
        result = await self._session.execute(stmt)
        return result.scalars().first()

    async def find_pending_by_email_and_competition(
        self, email: str, competition_id: CompetitionId
    ) -> Invitation | None:
        stmt = select(Invitation).where(
            and_(
                Invitation._invitee_email == email.strip().lower(),
                Invitation._competition_id == competition_id,
                Invitation._status == InvitationStatus.PENDING,
            )
        )
        result = await self._session.execute(stmt)
        return result.scalars().first()

    async def count_by_inviter(self, inviter_id: UserId, since: datetime) -> int:
        stmt = (
            select(func.count())
            .select_from(Invitation)
            .where(and_(Invitation._inviter_id == inviter_id, Invitation._created_at >= since))
        )
        result = await self._session.execute(stmt)
        return result.scalar() or 0

    async def find_open_personal_ids(
        self, competition_id: CompetitionId, now: datetime
    ) -> list[tuple[InvitationId, UserId | None]]:
        """Por SQL, solo los ids y a quién están atadas: sin cargar las de correo."""
        c = invitations_table.c
        stmt = select(c.id, c.invitee_user_id).where(
            c.competition_id == competition_id,
            c.invitee_email.is_(None),
            c.status == InvitationStatus.PENDING,
            c.expires_at > now,
        )
        return [(f.id, f.invitee_user_id) for f in await self._session.execute(stmt)]

    async def find_no_room_personal_ids(self, competition_id: CompetitionId) -> list[InvitationId]:
        """Por SQL, solo los ids."""
        c = invitations_table.c
        stmt = select(c.id).where(
            c.competition_id == competition_id,
            c.invitee_email.is_(None),
            c.status == InvitationStatus.NO_ROOM,
        )
        return list((await self._session.execute(stmt)).scalars())

    async def count_by_competition(
        self,
        competition_id: CompetitionId,
        status: InvitationStatus | None = None,
        since: datetime | None = None,
    ) -> int:
        conditions = [Invitation._competition_id == competition_id]
        if status is not None:
            conditions.append(Invitation._status == status)
        if since is not None:
            conditions.append(Invitation._created_at >= since)

        stmt = select(func.count()).select_from(Invitation).where(and_(*conditions))
        result = await self._session.execute(stmt)
        return result.scalar() or 0
