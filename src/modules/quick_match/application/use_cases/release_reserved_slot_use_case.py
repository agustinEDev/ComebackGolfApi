"""Caso de Uso: el creador libera el hueco reservado que ocupó un jugador (ADR-066)."""

import logging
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
from src.modules.quick_match.application.ports.round_achievements_publisher_interface import (
    RoundAchievementsPublisherInterface,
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

logger = logging.getLogger(__name__)


class ReleaseReservedSlotUseCase:
    """
    Vuelve el invitado («Juan Pérez») con lo anotado, y quien lo ocupó sale de la partida
    marcado como quitado por el creador: el enlace ya no le deja volver. Mientras se puede
    ocupar un hueco (sin empezar, en juego o hasta 48 h después de terminar).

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
        achievements: RoundAchievementsPublisherInterface | None = None,
    ):
        self._uow = uow
        self._user_uow = user_uow
        self._activity = activity
        self._buzon = buzon
        self._reloj = reloj
        # Para que los resultados ya publicados de los demás vuelvan a decir «Juan»
        self._achievements = achievements

    async def execute(self, request: ReleaseReservedSlotRequestDTO) -> QuickMatchResponseDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si no existe, o quien pide no está en ella (o la tiró)
            NotQuickMatchCreatorError: Si no es el creador
            SlotNotClaimedViolation: Si ese participante no ocupó un hueco
            SlotClaimWindowClosedViolation: Cancelada, o terminada hace más de 48 h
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

            # El último hoyo anotado al liberar: lo de su cola, como mucho uno más (ADR-066)
            ultimo = await self._uow.quick_match_hole_scores.last_scored_hole(partida.id)
            jugador = partida.release_slot(objetivo, self._reloj(), last_hole=ultimo)
            # Auditoría: solo ids
            logger.info(
                "Quick match %s: reserved slot %s released by creator %s (was user %s)",
                partida.id.value,
                hueco_id.value,
                requester_id.value,
                jugador.value,
            )
            # Lo anotado vuelve al invitado. Quién apuntó cada golpe no cambia: si lo
            # apuntó él, se queda su id, aunque ya no esté en la partida (es historia)
            await self._uow.quick_match_hole_scores.reassign_participant(
                partida.id, objetivo, hueco_id
            )
            await self._uow.quick_matches.update(partida)
            campo_nuevo = False
            terminada = partida.status == QuickMatchStatus.COMPLETED
            # Terminada, o en juego tras reabrirla (tiene su «reabierta»): se retira todo lo
            # que esa partida le publicó
            if terminada or partida.reopened_at is not None:
                campo_nuevo = await self._activity.withdraw_player(str(partida.id.value), jugador)
            elif partida.status.is_in_progress():
                await self._buzon.encola([AvisoPush.numero(jugador)])

        # Ya guardado: lo que sigue no puede deshacerlo
        if campo_nuevo:
            await self._activity.hand_over_new_course(str(partida.golf_course_id.value), [jugador])
        if terminada:
            await self._reescribe(str(partida.id.value))
        return await QuickMatchDTOMapper.to_response_dto(
            partida, self._user_uow, requester_id=requester_id
        )

    async def _reescribe(self, quick_match_id: str) -> None:
        """
        Los resultados ya publicados de los demás, en su sitio, con el invitado otra vez de
        rival o compañero (decisión del dueño, 10 dic 2026). Sin avisos; si falla, liberado
        igual.
        """
        if self._achievements is None:
            return
        try:
            await self._achievements.rewrite_results(quick_match_id)
        except Exception:
            logger.warning(
                "Could not rewrite the results of quick match %s", quick_match_id, exc_info=True
            )
