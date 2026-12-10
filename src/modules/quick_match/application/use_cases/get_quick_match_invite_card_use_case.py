"""Caso de Uso: lo que enseña de una partida rápida su enlace de invitación (ADR-066)."""

from src.modules.quick_match.application.dto.quick_match_dto import (
    GetQuickMatchInviteCardRequestDTO,
    QuickMatchInviteCardDTO,
)
from src.modules.quick_match.application.exceptions import QuickMatchNotFoundError
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.shared.domain.value_objects.estado_de_la_entrada import estado_de_la_entrada


class GetQuickMatchInviteCardUseCase:
    """Su creador, nombre, día, campo, formato, huecos y estado: nada de sus jugadores."""

    def __init__(self, uow: QuickMatchUnitOfWorkInterface):
        self._uow = uow

    async def execute(self, request: GetQuickMatchInviteCardRequestDTO) -> QuickMatchInviteCardDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si no existe
        """
        quick_match_id = request.quick_match_id
        async with self._uow:
            partida = await self._uow.quick_matches.find_by_id(QuickMatchId(quick_match_id))
        if partida is None:
            raise QuickMatchNotFoundError(f"Quick match not found: {quick_match_id}")
        libres = partida.free_places()
        estado = estado_de_la_entrada(abierta=partida.status.is_pending(), libres=libres)
        formato = partida.match_format or partida.scoring_format
        return QuickMatchInviteCardDTO(
            creator_id=partida.creator_id.value,
            name=partida.name,
            played_at=partida.played_at,
            golf_course_id=partida.golf_course_id.value,
            format=formato.value if formato is not None else "",
            free_places=libres,
            state=estado,
            player_ids=[p.user_id.value for p in partida.registered_participants() if p.user_id],
        )
