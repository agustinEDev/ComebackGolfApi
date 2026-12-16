"""In-Memory Invitation Repository para testing."""

from collections.abc import Callable
from datetime import datetime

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
from src.modules.user.domain.value_objects.user_id import UserId

QuitadoEn = Callable[[CompetitionId, UserId], datetime | None]


def _sin_quitar(_competition_id: CompetitionId, _user_id: UserId) -> datetime | None:
    return None


def _correo(email: str | None) -> str | None:
    """El correo como se guarda (sin mayúsculas ni espacios); vacío, ninguno."""
    return email.strip().lower() if email and email.strip() else None


def _para_quien(inv: Invitation, user_id: UserId, email: str | None) -> bool:
    """A su usuario o al correo al que se mandó antes de su alta."""
    correo = _correo(email)
    return inv.invitee_user_id == user_id or bool(correo and inv.invitee_email == correo)


def _viva(inv: Invitation, now: datetime) -> bool:
    """Pendiente sin caducar, o en espera de que se reabra, que esperando no caduca."""
    return inv.status.is_on_hold() or (inv.status.is_pending() and now < inv.expires_at)


class InMemoryInvitationRepository(InvitationRepositoryInterface):
    """Implementacion en memoria del repositorio de invitaciones para testing."""

    def __init__(self, quitado_en: QuitadoEn = _sin_quitar):
        """
        Args:
            quitado_en: Cuándo le quitó o rechazó el organizador (ADR-066), como lo mira el
                SQL: una invitación de antes ya no se puede aceptar. Suelto, nunca.
        """
        self._invitations: dict[InvitationId, Invitation] = {}
        self._quitado_en = quitado_en

    def _sin_baja_posterior(self, inv: Invitation, user_id: UserId | None) -> bool:
        quitado = self._quitado_en(inv.competition_id, user_id) if user_id else None
        return quitado is None or quitado < inv.created_at

    def _suya_y_aceptable(
        self, inv: Invitation, user_id: UserId, email: str | None, now: datetime
    ) -> bool:
        """PENDING, sin caducar en `now` y sin baja posterior, a su usuario o a su correo."""
        return (
            inv.status == InvitationStatus.PENDING
            and now < inv.expires_at
            and _para_quien(inv, user_id, email)
            and self._sin_baja_posterior(inv, user_id)
        )

    async def add(self, invitation: Invitation) -> None:
        self._invitations[invitation.id] = invitation

    async def update(self, invitation: Invitation) -> None:
        if invitation.id in self._invitations:
            self._invitations[invitation.id] = invitation

    async def find_by_id(self, invitation_id: InvitationId) -> Invitation | None:
        return self._invitations.get(invitation_id)

    async def find_by_id_for_update(self, invitation_id: InvitationId) -> Invitation | None:
        # En memoria no hay transacciones que bloquear
        return self._invitations.get(invitation_id)

    async def find_by_competition(
        self,
        competition_id: CompetitionId,
        status: InvitationStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Invitation]:
        results = [
            inv
            for inv in self._invitations.values()
            if inv.competition_id == competition_id and (status is None or inv.status == status)
        ]
        # Sort by created_at desc
        results.sort(key=lambda x: x.created_at, reverse=True)
        return results[offset : offset + limit]

    async def find_by_invitee_email(
        self,
        email: str,
        status: InvitationStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Invitation]:
        normalized_email = _correo(email)
        results = [
            inv
            for inv in self._invitations.values()
            if inv.invitee_email == normalized_email and (status is None or inv.status == status)
        ]
        results.sort(key=lambda x: x.created_at, reverse=True)
        return results[offset : offset + limit]

    async def find_by_invitee_user_id(
        self,
        user_id: UserId,
        status: InvitationStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Invitation]:
        results = [
            inv
            for inv in self._invitations.values()
            if inv.invitee_user_id == user_id and (status is None or inv.status == status)
        ]
        results.sort(key=lambda x: x.created_at, reverse=True)
        return results[offset : offset + limit]

    async def find_acceptable_ids(
        self, invitation_ids: list[InvitationId], now: datetime
    ) -> set[InvitationId]:
        return {
            i
            for i in invitation_ids
            if (inv := self._invitations.get(i)) is not None
            and inv.status == InvitationStatus.PENDING
            and now < inv.expires_at
            and self._sin_baja_posterior(inv, inv.invitee_user_id)
        }

    async def competiciones_con_invitacion_pendiente(
        self, user_id: UserId, email: str | None, now: datetime
    ) -> set[CompetitionId]:
        """Las competiciones con una invitación suya viva, sin las anteriores a una baja suya."""
        return {
            inv.competition_id
            for inv in self._invitations.values()
            if self._suya_y_viva(inv, user_id, email, now)
        }

    def _suya_y_viva(
        self, inv: Invitation, user_id: UserId, email: str | None, now: datetime
    ) -> bool:
        """Como `_suya_y_viva` del SQL (ADR-066)."""
        return (
            _viva(inv, now)
            and _para_quien(inv, user_id, email)
            and self._sin_baja_posterior(inv, user_id)
        )

    async def tiene_invitacion_viva(
        self, user_id: UserId, email: str | None, competition_id: CompetitionId, now: datetime
    ) -> bool:
        return any(
            inv.competition_id == competition_id and self._suya_y_viva(inv, user_id, email, now)
            for inv in self._invitations.values()
        )

    async def pendiente_de(
        self, user_id: UserId, email: str | None, competition_id: CompetitionId, now: datetime
    ) -> InvitacionPendiente | None:
        """Su invitación aún aceptable a esa competición, la más reciente: solo id y caducidad."""
        suyas = [
            inv
            for inv in self._invitations.values()
            if inv.competition_id == competition_id
            and self._suya_y_aceptable(inv, user_id, email, now)
        ]
        inv = max(suyas, key=lambda inv: inv.created_at, default=None)
        return InvitacionPendiente(inv.id, inv.expires_at, inv.created_at) if inv else None

    async def la_ultima_esta_retirada(
        self, user_id: UserId, email: str | None, competition_id: CompetitionId
    ) -> bool:
        suyas = [
            inv
            for inv in self._invitations.values()
            if inv.competition_id == competition_id and _para_quien(inv, user_id, email)
        ]
        ultima = max(suyas, key=lambda inv: inv.created_at, default=None)
        return ultima is not None and ultima.status == InvitationStatus.CANCELLED

    async def abiertas_de_para_actualizar(
        self, user_id: UserId, email: str | None, competition_id: CompetitionId
    ) -> list[Invitation]:
        return [
            inv
            for inv in self._invitations.values()
            if inv.competition_id == competition_id
            and inv.status in (InvitationStatus.PENDING, InvitationStatus.ON_HOLD)
            and _para_quien(inv, user_id, email)
        ]

    async def find_pending_by_competition(self, competition_id: CompetitionId) -> list[Invitation]:
        return [
            inv
            for inv in self._invitations.values()
            if inv.competition_id == competition_id and inv.status == InvitationStatus.PENDING
        ]

    async def find_by_competition_and_status_for_update(
        self, competition_id: CompetitionId, status: InvitationStatus
    ) -> list[Invitation]:
        return [
            inv
            for inv in self._invitations.values()
            if inv.competition_id == competition_id and inv.status == status
        ]

    async def find_by_email_competition_and_status(
        self, email: str, competition_id: CompetitionId, status: InvitationStatus
    ) -> Invitation | None:
        correo = _correo(email)
        return next(
            (
                inv
                for inv in self._invitations.values()
                if inv.invitee_email == correo
                and inv.competition_id == competition_id
                and inv.status == status
            ),
            None,
        )

    async def find_pending_by_email_and_competition(
        self, email: str, competition_id: CompetitionId
    ) -> Invitation | None:
        normalized_email = _correo(email)
        for inv in self._invitations.values():
            if (
                inv.invitee_email == normalized_email
                and inv.competition_id == competition_id
                and inv.status == InvitationStatus.PENDING
            ):
                return inv
        return None

    async def count_by_inviter(self, inviter_id: UserId, since: datetime) -> int:
        return sum(
            1
            for inv in self._invitations.values()
            if inv.inviter_id == inviter_id and inv.created_at >= since
        )

    async def find_open_personal_ids(
        self, competition_id: CompetitionId, now: datetime
    ) -> list[tuple[InvitationId, UserId | None]]:
        return [
            (inv.id, inv.invitee_user_id)
            for inv in self._invitations.values()
            if inv.competition_id == competition_id
            and inv.is_personal
            and inv.status == InvitationStatus.PENDING
            and inv.expires_at > now
        ]

    async def find_no_room_personal_ids(self, competition_id: CompetitionId) -> list[InvitationId]:
        return [
            inv.id
            for inv in self._invitations.values()
            if inv.competition_id == competition_id
            and inv.is_personal
            and inv.status == InvitationStatus.NO_ROOM
        ]

    async def count_by_competition(
        self,
        competition_id: CompetitionId,
        status: InvitationStatus | None = None,
        since: datetime | None = None,
    ) -> int:
        return sum(
            1
            for inv in self._invitations.values()
            if inv.competition_id == competition_id
            and (status is None or inv.status == status)
            and (since is None or inv.created_at >= since)
        )
