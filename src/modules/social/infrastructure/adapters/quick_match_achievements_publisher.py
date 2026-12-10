"""Adaptador: `quick_match` publica sus logros a traves del modulo social."""

import logging
from datetime import datetime

from src.modules.quick_match.application.ports.round_achievements_publisher_interface import (
    RoundAchievementsPublisherInterface,
)
from src.modules.social.application.use_cases.publish_quick_match_result_use_case import (
    PublishQuickMatchResultUseCase,
)
from src.modules.social.application.use_cases.publish_round_achievements_use_case import (
    PublishRoundAchievementsUseCase,
)
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class QuickMatchAchievementsPublisher(RoundAchievementsPublisherInterface):
    """
    Une los dos modulos sin que ninguno importe al otro.

    `quick_match` conoce solo su puerto; `social` conoce solo su caso de uso.
    Este adaptador vive en infraestructura, que es donde el proyecto permite
    conocer ambos lados.

    Al cerrar la partida publica dos cosas: los logros de cada vuelta y como
    acabo cada jugador (BE-2). Cada una por su lado: si una falla, la otra sale
    igual, y ninguna tumba el cierre.
    """

    def __init__(
        self,
        publish_use_case: PublishRoundAchievementsUseCase,
        result_use_case: PublishQuickMatchResultUseCase | None = None,
    ):
        self._publish = publish_use_case
        self._result = result_use_case

    async def publish(
        self,
        quick_match_id: str,
        published_at: datetime | None = None,
        finished_by: UserId | None = None,
    ) -> int:
        publicados = 0
        try:
            publicados += await self._publish.execute(quick_match_id, published_at=published_at)
        except Exception:
            logger.warning(
                "Could not publish achievements for quick match %s", quick_match_id, exc_info=True
            )
        if self._result is not None:
            try:
                publicados += await self._result.execute(
                    quick_match_id, published_at=published_at, finished_by=finished_by
                )
            except Exception:
                logger.warning(
                    "Could not publish the result of quick match %s", quick_match_id, exc_info=True
                )
        return publicados

    async def publish_claimed(
        self, quick_match_id: str, player: UserId, finished_at: datetime | None
    ) -> int:
        """
        Lo de quien ocupa el hueco reservado de una terminada (ADR-066): en su sitio (la
        fecha con la que salió la partida, o su fin si no salió nada) y solo para él. Como
        si él la hubiera terminado: su resultado sin alerta, solo el número.
        """
        fecha: datetime | None = None
        if self._result is not None:
            try:
                fecha = await self._result.published_at_of(quick_match_id)
            except Exception:
                logger.warning(
                    "Could not read when quick match %s was published",
                    quick_match_id,
                    exc_info=True,
                )
        fecha = fecha or finished_at
        publicados = 0
        try:
            publicados += await self._publish.execute(
                quick_match_id, published_at=fecha, only_for=[player]
            )
        except Exception:
            logger.warning(
                "Could not publish claimed achievements of quick match %s",
                quick_match_id,
                exc_info=True,
            )
        if self._result is not None:
            try:
                publicados += await self._result.execute(
                    quick_match_id, published_at=fecha, finished_by=player, only_for=[player]
                )
            except Exception:
                logger.warning(
                    "Could not publish the claimed result of quick match %s",
                    quick_match_id,
                    exc_info=True,
                )
        # Los demás ya le tienen de rival o compañero con su cuenta, no como invitado
        await self._reescribe(quick_match_id)
        return publicados

    async def rewrite_results(self, quick_match_id: str) -> int:
        return await self._reescribe(quick_match_id)

    async def _reescribe(self, quick_match_id: str) -> int:
        """Los resultados ya publicados, en su sitio; si falla, no sale de aquí."""
        if self._result is None:
            return 0
        try:
            return await self._result.rewrite(quick_match_id)
        except Exception:
            logger.warning(
                "Could not rewrite the results of quick match %s", quick_match_id, exc_info=True
            )
            return 0
