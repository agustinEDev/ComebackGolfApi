"""Caso de Uso: el creador libera el hueco reservado que ocupó un jugador (ADR-066)."""

from collections.abc import Callable
from datetime import datetime

from src.modules.quick_match.application.dto.quick_match_dto import (
    QuickMatchResponseDTO,
    ReleaseReservedSlotRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.application.ports.quick_match_activity_interface import (
    QuickMatchActivityInterface,
)
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    SlotNotClaimedViolation,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class ReleaseReservedSlotUseCase:
    """
    Vuelve el invitado («Juan Pérez») con lo anotado, y quien lo ocupó sale de la partida
    marcado como quitado por el creador: el enlace ya no le deja volver. Mientras se puede
    ocupar un hueco (sin empezar, en juego o hasta 7x24 h después de terminar).

    En una sola transacción con la partida bloqueada: sus golpes vuelven al invitado y, si
    estaba terminada, se retira de Actividad lo que publicó para él (si falla, no se
    libera). Después, si tenía por ella su «campo nuevo», se cede a otra vuelta suya. En
    juego, su número del icono (una partida menos).
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        activity: QuickMatchActivityInterface,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._user_uow = user_uow
        self._activity = activity
        self._buzon = buzon
        self._reloj = reloj

    async def execute(self, request: ReleaseReservedSlotRequestDTO) -> QuickMatchResponseDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si no existe, o quien pide no está en ella (o la tiró)
            NotQuickMatchCreatorError: Si no es el creador
            SlotNotClaimedViolation: Si ese participante no ocupó un hueco
            SlotClaimWindowClosedViolation: Cancelada, o terminada hace más de 7x24 h
        """
        requester_id = UserId(request.requester_id)
        yo = ParticipantId(requester_id.value)
        objetivo = ParticipantId(request.target_participant_id)
        async with self._uow:
            partida = await self._uow.quick_matches.find_by_id_for_update(
                QuickMatchId(request.quick_match_id)
            )
            if partida is None or not partida.is_participant(yo) or partida.is_hidden_for(yo):
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
            if partida.creator_id != requester_id:
                raise NotQuickMatchCreatorError("Only the creator can release a reserved slot.")
            ocupado = partida.find_participant(objetivo)
            if ocupado is None or ocupado.claimed_slot is None:
                raise SlotNotClaimedViolation(f"{objetivo} did not claim a reserved slot.")
            hueco_id = ocupado.claimed_slot.slot_id

            jugador = partida.release_slot(objetivo, self._reloj())
            for golpe in await self._uow.quick_match_hole_scores.find_by_match(partida.id):
                if golpe.participant_id == objetivo:
                    golpe.reassign_to(hueco_id)
                    await self._uow.quick_match_hole_scores.update(golpe)
            await self._uow.quick_matches.update(partida)
            campo_nuevo = False
            if partida.status == QuickMatchStatus.COMPLETED:
                campo_nuevo = await self._activity.withdraw_player(str(partida.id.value), jugador)
            elif partida.status.is_in_progress():
                await self._buzon.encola([AvisoPush.numero(jugador)])

        if campo_nuevo:
            await self._activity.hand_over_new_course(str(partida.golf_course_id.value), [jugador])
        return await QuickMatchDTOMapper.to_response_dto(
            partida, self._user_uow, requester_id=requester_id
        )
