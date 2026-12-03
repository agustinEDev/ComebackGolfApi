"""Adaptador: las partidas rápidas en juego las cuenta su módulo (ADR-063)."""

from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.social.application.ports.pending_actions_interface import (
    QuickMatchesInPlayInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class QuickMatchesInPlayAdapter(QuickMatchesInPlayInterface):
    """
    Con el mismo recuento que la lista de la web (`count_for_user`): en las que participa
    y no ha escondido, IN_PROGRESS. Una consulta.
    """

    def __init__(self, uow: QuickMatchUnitOfWorkInterface):
        self._uow = uow

    async def count_in_play(self, user_id: UserId) -> int:
        async with self._uow:
            return await self._uow.quick_matches.count_for_user(
                user_id, status=QuickMatchStatus.IN_PROGRESS
            )
