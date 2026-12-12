"""Caso de Uso: Registrar/actualizar el score propio de un hoyo (anotadores)."""

from collections.abc import Callable
from datetime import datetime

from src.modules.quick_match.application.dto.quick_match_dto import (
    HoleScoreResponseDTO,
    SubmitHoleScoreRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotAScorerError,
    NotQuickMatchParticipantError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.services.hora_de_anotar import (
    anotado_antes_del_cambio,
    guardar_el_golpe,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    InvalidHoleScoreViolation,
    InvalidQuickMatchStatusViolation,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class SubmitQuickMatchHoleScoreUseCase:
    """
    Registra o actualiza el score propio de un jugador para un hoyo.

    Modelo simple (v1): sin validacion dual jugador/marcador. Solo un anotador
    configurado (`scorer_ids`) puede registrar su propio score, y solo
    mientras la partida esta IN_PROGRESS. Para registrar el score de otro
    participante (invitado o no anotador), usar SubmitProxyHoleScoreUseCase.
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        # La hora del servidor, para el margen de la cola sin cobertura (ADR-066)
        self._reloj = reloj

    async def execute(self, request: SubmitHoleScoreRequestDTO) -> HoleScoreResponseDTO:
        player_id = UserId(request.player_user_id)
        participant_id = ParticipantId(player_id.value)
        quick_match_id = QuickMatchId(request.quick_match_id)

        async with self._uow:
            quick_match = await self._uow.quick_matches.find_by_id_for_update(quick_match_id)
            if not quick_match:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")

            # Lo que anotó sin cobertura en el hueco que el creador le liberó, antes de
            # liberarlo, entra en el hueco (2.ª pasada del Kind, ADR-066)
            hueco = self._hueco_liberado(quick_match, player_id, request)
            if hueco is None:
                self._exigir_que_anota(quick_match, participant_id, request)
            self._exigir_el_golpe(quick_match, request)
            hole_score = await guardar_el_golpe(
                self._uow,
                quick_match_id,
                request.hole_number,
                hueco.participant_id if hueco is not None else participant_id,
                request.score,
                anotado_por=participant_id,
                llega_tarde=request.annotated_at if hueco is not None else None,
            )

        return HoleScoreResponseDTO(
            hole_number=hole_score.hole_number,
            participant_id=hole_score.participant_id.value,
            score=hole_score.score,
            recorded_by_participant_id=hole_score.recorded_by_participant_id.value,
        )

    @staticmethod
    def _exigir_que_anota(
        quick_match: QuickMatch, participant_id: ParticipantId, request: SubmitHoleScoreRequestDTO
    ) -> None:
        """
        Que juegue en ella, la vea y anote.

        Raises:
            NotQuickMatchParticipantError, QuickMatchNotFoundError, NotAScorerError
        """
        if not quick_match.is_participant(participant_id):
            raise NotQuickMatchParticipantError("You are not a participant of this quick match.")
        # Para quien la tiró a su papelera ya no existe, también para anotar (una
        # reabierta vuelve a estar en juego; revisión de seguridad, API #146)
        if quick_match.is_hidden_for(participant_id):
            raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
        # Fuera de juego manda el error de estado (`_exigir_el_golpe`), como siempre
        if quick_match.status == QuickMatchStatus.IN_PROGRESS and not quick_match.is_scorer(
            participant_id
        ):
            raise NotAScorerError(
                "Only a configured scorer can self-report a hole score. "
                "Ask a scorer to record it for you."
            )

    @staticmethod
    def _exigir_el_golpe(quick_match: QuickMatch, request: SubmitHoleScoreRequestDTO) -> None:
        """
        En juego, y la raya solo donde se puede recoger. Los mismos para el hueco liberado.

        Raises:
            InvalidQuickMatchStatusViolation, InvalidHoleScoreViolation
        """
        if quick_match.status != QuickMatchStatus.IN_PROGRESS:
            raise InvalidQuickMatchStatusViolation(
                "Scores can only be submitted while the quick match is IN_PROGRESS."
            )
        if request.score is None and not quick_match.allows_picked_up_holes():
            raise InvalidHoleScoreViolation(
                "A picked-up hole cannot be recorded in a Medal match: "
                "stroke play requires holing out on every hole."
            )

    def _hueco_liberado(
        self, quick_match: QuickMatch, player_id: UserId, request: SubmitHoleScoreRequestDTO
    ) -> QuickMatchParticipant | None:
        """
        El hueco que el creador le liberó, si se anotaba mientras lo ocupaba y el golpe vale
        para él (`anotado_antes_del_cambio`: antes de liberarlo o justo entonces, dentro del
        margen de la cola y no antes de empezar). Si no, ninguno.
        """
        hueco = quick_match.slot_released_from(player_id)
        liberado = hueco.released_claim if hueco is not None else None
        if hueco is None or liberado is None or not liberado.was_scorer:
            return None
        vale = anotado_antes_del_cambio(
            request.annotated_at, liberado.released_at, quick_match.started_at, self._reloj()
        )
        return hueco if vale else None
