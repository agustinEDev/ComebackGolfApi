"""Adaptador: los bloqueos entre usuarios, de las amistades de social (ADR-066)."""

from collections.abc import Collection

from src.modules.invite_link.application.ports.bloqueos_port import IBloqueosDeLosEnlaces
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class BloqueosDeLosEnlacesAdapter(IBloqueosDeLosEnlaces):
    """Con quién tiene un bloqueo `uno`, lo pusiera quien lo pusiera, en una consulta."""

    def __init__(self, social_uow: SocialUnitOfWorkInterface):
        self._social_uow = social_uow

    async def hay_bloqueo(self, uno: UserId, otros: Collection[UserId]) -> bool:
        async with self._social_uow:
            bloqueados = set(await self._social_uow.friendships.find_blocked_ids(uno))
        return any(otro in bloqueados for otro in otros)
