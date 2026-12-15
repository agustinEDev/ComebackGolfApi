"""Caso de Uso: Borrar una partida sin empezar al «Cancelar» el asistente (ADR-067)."""

import logging

from src.modules.quick_match.application.dto.quick_match_dto import (
    DeletePendingQuickMatchRequestDTO,
    DeletePendingQuickMatchResponseDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotFromWizardError,
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.ports.enlaces_de_los_huecos_interface import (
    IEnlacesDeLosHuecos,
)
from src.modules.quick_match.application.ports.quick_match_activity_interface import (
    QuickMatchActivityInterface,
)
from src.modules.quick_match.application.services.borrado_de_la_pendiente import (
    borra_la_pendiente,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    InvalidQuickMatchStatusViolation,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class DeletePendingQuickMatchUseCase:
    """
    El creador cancela el asistente: la partida sin empezar se borra entera, con sus sitios
    y sus jugadores, y sus enlaces personales quedan anulados (quien abra uno lo ve anulado).
    Solo la del asistente (`from_wizard`): una ya empezada, u otra pendiente, no se borra así.
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        enlaces: IEnlacesDeLosHuecos,
        actividad: QuickMatchActivityInterface,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._uow = uow
        self._enlaces = enlaces
        # Lo que dejó en Actividad se olvida con ella, en su transacción
        self._actividad = actividad
        # El número de quien ya estaba dentro, en la misma transacción (ADR-063)
        self._buzon = buzon

    async def execute(
        self, request: DeletePendingQuickMatchRequestDTO
    ) -> DeletePendingQuickMatchResponseDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si no existe
            NotQuickMatchCreatorError: Si no es su creador
            InvalidQuickMatchStatusViolation: Si ya empezó
            NotFromWizardError: Si es otra pendiente (se cancela con `/cancel`)
        """
        quick_match_id = request.quick_match_id
        quien = UserId(request.requester_id)

        def se_borra(leida: QuickMatch | None) -> bool:
            """Quién puede, antes de bloquear nada (el creador de una partida no cambia)."""
            if leida is None:
                raise QuickMatchNotFoundError(f"Quick match not found: {quick_match_id}")
            if leida.creator_id != quien:
                raise NotQuickMatchCreatorError("Only the creator can delete the quick match.")
            if not leida.status.is_pending():
                raise InvalidQuickMatchStatusViolation("Only a pending quick match is deleted.")
            if not leida.from_wizard:
                raise NotFromWizardError("Only the wizard's pending match is deleted.")
            return True

        borrada = await borra_la_pendiente(
            self._uow,
            self._enlaces,
            self._buzon,
            self._actividad,
            QuickMatchId(quick_match_id),
            se_borra,
        )
        if borrada is None:
            # La empezó entre medias (otra pestaña): no se toca
            raise InvalidQuickMatchStatusViolation("Only a pending quick match is deleted.")
        logger.info("Pending quick match %s deleted by its creator", quick_match_id)
        return DeletePendingQuickMatchResponseDTO(quick_match_id=quick_match_id)
