"""Repositorio de enlaces en memoria, para los tests."""

from datetime import datetime
from uuid import UUID

from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.repositories.invite_link_repository_interface import (
    InviteLinkRepositoryInterface,
)
from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.value_objects.user_id import UserId


class InMemoryInviteLinkRepository(InviteLinkRepositoryInterface):
    """Como la tabla: uno de grupo vivo por destino, y uno personal por hueco."""

    def __init__(self) -> None:
        self._links: dict[InviteLinkId, InviteLink] = {}

    async def find_by_id(self, link_id: InviteLinkId) -> InviteLink | None:
        return self._links.get(link_id)

    async def find_by_id_for_update(self, link_id: InviteLinkId) -> InviteLink | None:
        return self._links.get(link_id)

    async def find_by_id_for_share(self, link_id: InviteLinkId) -> InviteLink | None:
        return self._links.get(link_id)

    async def last_for_target(
        self, target_kind: InviteTargetKind, target_id: UUID
    ) -> InviteLink | None:
        suyos = [
            link
            for link in self._links.values()
            if link.target_kind is target_kind
            and link.target_id == target_id
            and link.personal_for is None
        ]
        # Como el SQL: en el mismo instante, el de id mayor
        return max(suyos, key=lambda link: (link.created_at, link.id.value), default=None)

    async def find_live_for_target(
        self, target_kind: InviteTargetKind, target_id: UUID, personal_for: UUID | None = None
    ) -> InviteLink | None:
        if target_kind is InviteTargetKind.QUICK_MATCH and personal_for is None:
            # Una partida rápida no tiene enlace de grupo (ADR-067), como en la base
            return None
        return next(
            (
                link
                for link in self._links.values()
                if link.revoked_at is None
                and link.target_kind is target_kind
                and link.target_id == target_id
                and link.personal_for == personal_for
            ),
            None,
        )

    async def lock_target(self, target_kind: InviteTargetKind, target_id: UUID) -> None:
        return None

    async def count_created_by_since(self, user_id: UserId, since: datetime) -> int:
        return sum(
            1
            for link in self._links.values()
            if link.created_by == user_id and link.created_at >= since
        )

    async def add_unless_one_is_live(self, link: InviteLink) -> InviteLink:
        vivo = await self.find_live_for_target(link.target_kind, link.target_id, link.personal_for)
        if vivo is not None:
            return vivo
        self._links[link.id] = link
        return link

    async def update(self, link: InviteLink) -> None:
        self._links[link.id] = link
