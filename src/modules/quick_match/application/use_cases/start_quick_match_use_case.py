"""Caso de Uso: Iniciar una Partida Rapida."""

from src.modules.quick_match.application.dto.quick_match_dto import (
    QuickMatchResponseDTO,
    StartQuickMatchRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.application.services.numero_del_icono import numeros_de_la_partida
from src.modules.quick_match.application.services.roster_checks import profile_handicaps
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class StartQuickMatchUseCase:
    """
    El creador inicia la partida una vez el roster esta completo.

    Debe indicar `scorer_ids`: entre 1 y 4 participantes registrados (siempre
    incluyendo al creador) que seran quienes anoten los resultados. El resto
    de participantes (invitados o registrados no seleccionados) tendran su
    puntuacion registrada por delegacion.
    """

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

    async def execute(self, request: StartQuickMatchRequestDTO) -> QuickMatchResponseDTO:
        """Empieza la partida y fija el índice con el que juega cada uno (BE #514)."""
        requester_id = UserId(request.requester_id)
        scorer_ids = [ParticipantId(sid) for sid in request.scorer_ids]

        async with self._uow:
            quick_match = await self._uow.quick_matches.find_by_id_for_update(
                QuickMatchId(request.quick_match_id)
            )
            if not quick_match:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")

            if quick_match.creator_id != requester_id:
                raise NotQuickMatchCreatorError("Only the creator can start the quick match.")

            # Los perfiles se leen ANTES de empezar: la consulta volcaría a la BD
            # una partida ya en juego y aún sin fijar
            profile_handicaps = await self._profile_handicaps(quick_match)
            quick_match.start(scorer_ids)
            # Cada uno juega la partida con el índice que tiene ahora (BE #514):
            # si no, un cambio posterior del perfil recalculaba sus golpes y sus
            # puntos en todas las partidas ya jugadas
            quick_match.freeze_handicaps(profile_handicaps)
            await self._uow.quick_matches.update(quick_match)
            # Una partida más en juego para cada jugador con cuenta
            await self._buzon.encola(numeros_de_la_partida(quick_match, actor_id=requester_id))

        return await QuickMatchDTOMapper.to_response_dto(
            quick_match, self._user_uow, requester_id=requester_id
        )

    async def _profile_handicaps(self, quick_match: QuickMatch) -> dict[UserId, float | None]:
        """El del perfil de cada registrado, dentro de la transacción (ver `profile_handicaps`)."""
        user_ids = [p.user_id for p in quick_match.participants if p.user_id is not None]
        return await profile_handicaps(self._user_uow, user_ids)
