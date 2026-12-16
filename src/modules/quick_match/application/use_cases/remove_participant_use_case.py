"""Caso de Uso: Eliminar un participante (leave o kick por el creador)."""

import logging

from src.modules.quick_match.application.dto.quick_match_dto import (
    QuickMatchResponseDTO,
    RemoveParticipantRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotAuthorizedToRemoveError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.application.ports.enlaces_de_los_huecos_interface import (
    IEnlacesDeLosHuecos,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class RemoveParticipantUseCase:
    """
    Elimina a un participante de una partida rapida.

    Autorizacion: el propio participante registrado (leave) o el creador
    (kick, unica via posible para eliminar a un invitado sin cuenta).

    Quitar el hueco libre de un invitado por WhatsApp anula su enlace personal, en la
    misma transacción (ADR-067).
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        enlaces: IEnlacesDeLosHuecos,
    ):
        self._uow = uow
        self._user_uow = user_uow
        self._enlaces = enlaces

    async def execute(self, request: RemoveParticipantRequestDTO) -> QuickMatchResponseDTO:
        requester_id = UserId(request.requester_id)
        requester_participant_id = ParticipantId(requester_id.value)
        target_participant_id = ParticipantId(request.target_participant_id)

        partida_id = QuickMatchId(request.quick_match_id)
        is_self_leave = requester_participant_id == target_participant_id
        async with self._uow:
            # Quién puede, antes de bloquear nada (el creador de una partida no cambia)
            sin_bloquear = await self._uow.quick_matches.find_by_id(partida_id)
            if not sin_bloquear:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
            is_creator = sin_bloquear.creator_id == requester_id
            if not (is_self_leave or is_creator):
                raise NotAuthorizedToRemoveError(
                    "Only the participant themselves or the creator can remove a participant."
                )
            # El enlace del hueco (si lo es) antes que la partida, como al entrar con él
            await self._enlaces.bloquea_el_del_hueco(
                request.quick_match_id, target_participant_id.value
            )
            quick_match = await self._uow.quick_matches.find_by_id_for_update(partida_id)
            if not quick_match:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")

            quitado = quick_match.find_participant(target_participant_id)
            # Si le quita el creador, se recuerda: el enlace no le deja volver (ADR-066)
            quick_match.remove_participant(
                target_participant_id, by_creator=is_creator and not is_self_leave
            )
            await self._uow.quick_matches.update(quick_match)
            if quitado is not None and quitado.is_open_slot:
                await self._enlaces.anula_el_del_hueco(
                    quick_match.id.value, target_participant_id.value
                )
            # Auditoría: solo ids (quién quitó a quién, o si se fue él)
            logger.info(
                "Quick match %s: participant %s removed by %s (left on own: %s)",
                quick_match.id.value,
                target_participant_id.value,
                requester_id.value,
                is_self_leave,
            )

        return await QuickMatchDTOMapper.to_response_dto(
            quick_match, self._user_uow, requester_id=requester_id
        )
