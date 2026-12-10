"""
Caso de Uso: publicar lo de quien ocupó el hueco reservado de una partida ya terminada
(ADR-066), después de guardar.
"""

import logging

from src.modules.quick_match.application.dto.quick_match_dto import (
    PublishClaimedSlotRequestDTO,
    PublishClaimedSlotResponseDTO,
)
from src.modules.quick_match.application.ports.round_achievements_publisher_interface import (
    RoundAchievementsPublisherInterface,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class PublishClaimedSlotUseCase:
    """
    Lo llama quien ocupó el hueco cuando su transacción ya está confirmada: nunca dentro de
    ella. Relee la partida (fresca) y, si sigue terminada y él sigue en el hueco, publica
    su resultado y sus logros en su sitio y sin alerta, y reescribe los de los demás. Si
    algo falla, no sale: ya está dentro, como al terminar la partida.
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        achievements: RoundAchievementsPublisherInterface,
    ):
        self._uow = uow
        self._achievements = achievements

    async def execute(self, request: PublishClaimedSlotRequestDTO) -> PublishClaimedSlotResponseDTO:
        quick_match_id = request.quick_match_id
        jugador = UserId(request.user_id)
        async with self._uow:
            partida = await self._uow.quick_matches.find_by_id(QuickMatchId(quick_match_id))
        if partida is None or partida.status != QuickMatchStatus.COMPLETED:
            return PublishClaimedSlotResponseDTO(published=False)
        suyo = partida.find_participant(ParticipantId(jugador.value))
        if suyo is None or suyo.claimed_slot is None:
            return PublishClaimedSlotResponseDTO(published=False)
        try:
            await self._achievements.publish_claimed(
                str(partida.id.value), jugador, partida.finished_at
            )
        except Exception:
            logger.warning(
                "Could not publish a claimed slot of quick match %s", quick_match_id, exc_info=True
            )
            return PublishClaimedSlotResponseDTO(published=False)
        return PublishClaimedSlotResponseDTO(published=True)
