"""Caso de Uso: el creador pone el equipo de un participante (ADR-066)."""

from src.modules.quick_match.application.dto.quick_match_dto import (
    QuickMatchResponseDTO,
    SetParticipantTeamRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class SetParticipantTeamUseCase:
    """
    En una partida por parejas, mientras está pendiente: el equipo de quien entró sin él
    con el enlace, o el cambio de equipo de otro si en el nuevo cabe. Solo el creador.
    """

    def __init__(self, uow: QuickMatchUnitOfWorkInterface, user_uow: UserUnitOfWorkInterface):
        self._uow = uow
        self._user_uow = user_uow

    async def execute(self, request: SetParticipantTeamRequestDTO) -> QuickMatchResponseDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si no existe
            NotQuickMatchCreatorError: Si no es el creador
            InvalidTeamAssignmentViolation, QuickMatchFullViolation,
            InvalidQuickMatchStatusViolation, NotQuickMatchParticipantViolation: del dominio
        """
        requester_id = UserId(request.requester_id)
        async with self._uow:
            quick_match = await self._uow.quick_matches.find_by_id_for_update(
                QuickMatchId(request.quick_match_id)
            )
            if not quick_match:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
            if quick_match.creator_id != requester_id:
                raise NotQuickMatchCreatorError("Only the quick match creator can set teams.")
            quick_match.assign_team(ParticipantId(request.target_participant_id), request.team)
            await self._uow.quick_matches.update(quick_match)

        return await QuickMatchDTOMapper.to_response_dto(
            quick_match, self._user_uow, requester_id=requester_id
        )
