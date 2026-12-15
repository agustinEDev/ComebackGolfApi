"""Caso de Uso: lo que enseña de una partida rápida su enlace de invitación (ADR-066)."""

from collections.abc import Callable
from datetime import datetime

from src.modules.quick_match.application.dto.quick_match_dto import (
    GetQuickMatchInviteCardRequestDTO,
    QuickMatchInviteCardDTO,
    ReservedSlotDTO,
)
from src.modules.quick_match.application.exceptions import QuickMatchNotFoundError
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.estado_de_la_entrada import estado_de_la_entrada


class GetQuickMatchInviteCardUseCase:
    """
    Su creador, nombre, día, campo, formato, plazas y estado (OPEN solo si hay plaza libre
    sin empezar); de sus jugadores, solo los huecos reservados sin ocupar, mientras se
    pueden ocupar, con su barra y sin su nombre (el enlace personal de cada uno, ADR-067).
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._reloj = reloj

    async def execute(self, request: GetQuickMatchInviteCardRequestDTO) -> QuickMatchInviteCardDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si no existe
        """
        quick_match_id = request.quick_match_id
        # Sin `async with`: solo lee, y no confirma la transacción de quien llama (pedir un
        # enlace personal la vuelve a leer con el destino bloqueado, ADR-067)
        partida = await self._uow.quick_matches.find_by_id(QuickMatchId(quick_match_id))
        if partida is None:
            raise QuickMatchNotFoundError(f"Quick match not found: {quick_match_id}")
        libres = partida.free_places()
        estado = estado_de_la_entrada(abierta=partida.status.is_pending(), libres=libres)
        huecos = (
            [
                ReservedSlotDTO(
                    participant_id=h.participant_id.value,
                    tee_color=h.tee_color.value if h.tee_color else None,
                    tee_gender=h.tee_gender.value if h.tee_gender else None,
                    tee_editable=partida.status.is_pending(),
                )
                for h in partida.open_slots()
            ]
            if partida.slots_claimable_at(self._reloj())
            else []
        )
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
            reserved_slots=huecos,
        )
