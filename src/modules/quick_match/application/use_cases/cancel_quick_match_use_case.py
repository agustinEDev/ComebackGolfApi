"""Caso de Uso: Cancelar una Partida Rapida."""

from src.modules.quick_match.application.dto.quick_match_dto import QuickMatchResponseDTO
from src.modules.quick_match.application.exceptions import (
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.application.services.numero_del_icono import numeros_de_la_partida
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class CancelQuickMatchUseCase:
    """El creador cancela la partida."""

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._uow = uow
        self._user_uow = user_uow
        # El número del icono, en la misma transacción que el cambio (ADR-063)
        self._buzon = buzon

    async def execute(
        self, quick_match_id_raw: str, requester_id_raw: str
    ) -> QuickMatchResponseDTO:
        requester_id = UserId(requester_id_raw)

        async with self._uow:
            # Bloqueada: el cierre automático también la escribe (23 oct 2026)
            quick_match = await self._uow.quick_matches.find_by_id_for_update(
                QuickMatchId(quick_match_id_raw)
            )
            if not quick_match:
                raise QuickMatchNotFoundError(f"Quick match not found: {quick_match_id_raw}")

            if quick_match.creator_id != requester_id:
                raise NotQuickMatchCreatorError("Only the creator can cancel the quick match.")

            quick_match.cancel()
            await self._uow.quick_matches.update(quick_match)
            # Una partida menos en juego para cada jugador con cuenta
            await self._buzon.encola(numeros_de_la_partida(quick_match, actor_id=requester_id))

        return await QuickMatchDTOMapper.to_response_dto(
            quick_match, self._user_uow, requester_id=requester_id
        )
