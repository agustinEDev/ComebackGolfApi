"""
Caso de Uso: mirar, sin bloquear nada, la barra que elige quien va a ocupar un hueco con su
enlace personal (ADR-067). Quien llama aún no ha bloqueado (ni gastado) el enlace; ocupar la
vuelve a mirar con la partida bloqueada.
"""

from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.quick_match.application.dto.quick_match_dto import CheckSlotTeeRequestDTO
from src.modules.quick_match.application.services.barra_al_entrar import barra_elegida
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId


class CheckSlotTeeUseCase:
    """Si la partida o el hueco ya no están, no dice nada: ocupar dirá por qué."""

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        campos: GolfCourseUnitOfWorkInterface | None = None,
    ):
        self._uow = uow
        self._campos = campos

    async def execute(self, request: CheckSlotTeeRequestDTO) -> None:
        """
        Raises:
            TeeLockedError: Si es otra que la del hueco y la partida ya empezó
            InvalidTeeSelectionError: Si el campo no la tiene (o no hay con qué mirarlo)
        """
        if request.tee_color is None:
            return
        async with self._uow:
            partida = await self._uow.quick_matches.find_by_id(QuickMatchId(request.quick_match_id))
        hueco = (
            partida.find_participant(ParticipantId(request.participant_id))
            if partida is not None
            else None
        )
        if partida is not None and hueco is not None:
            await barra_elegida(self._campos, partida, hueco, request.tee_color, request.tee_gender)
