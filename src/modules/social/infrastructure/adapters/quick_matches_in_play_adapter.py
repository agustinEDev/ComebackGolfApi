"""Adaptador: las partidas rápidas en juego las cuenta su módulo (ADR-063)."""

from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.social.application.ports.pending_actions_interface import (
    QuickMatchesInPlay,
    QuickMatchesInPlayInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

MAX_IDS = 100


class QuickMatchesInPlayAdapter(QuickMatchesInPlayInterface):
    """
    Con el mismo recuento que la lista de la web (`count_for_user`): en las que participa
    y no ha escondido, IN_PROGRESS. Y cuáles (las primeras `MAX_IDS`, de sobra: el número
    se queda en 99), para no contar dos veces su aviso «reabierta». Dos consultas.
    """

    def __init__(self, uow: QuickMatchUnitOfWorkInterface):
        self._uow = uow

    async def in_play(self, user_id: UserId) -> QuickMatchesInPlay:
        en_juego = QuickMatchStatus.IN_PROGRESS
        async with self._uow:
            total = await self._uow.quick_matches.count_for_user(user_id, status=en_juego)
            partidas = (
                await self._uow.quick_matches.list_for_user(user_id, status=en_juego, limit=MAX_IDS)
                if total
                else []
            )
        return QuickMatchesInPlay(total=total, ids=frozenset(str(p.id.value) for p in partidas))
