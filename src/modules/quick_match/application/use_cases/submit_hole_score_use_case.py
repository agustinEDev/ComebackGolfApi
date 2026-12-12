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
from src.modules.quick_match.application.services.guardado_del_golpe import (
    exigir_en_juego,
    exigir_la_raya,
    guardar_el_golpe,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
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

            if quick_match.is_participant(participant_id):
                self._exigir_que_anota(quick_match, participant_id, request)
                exigir_en_juego(quick_match)
                exigir_la_raya(quick_match, request.score)
                hole_score = await guardar_el_golpe(
                    self._uow,
                    quick_match,
                    request.hole_number,
                    participant_id,
                    request.score,
                    anotado_por=participant_id,
                )
                return _respuesta(hole_score)

            # Ya no juega: lo que anotó sin cobertura en el hueco que el creador le liberó,
            # antes de liberarlo, rellena el hueco (2.ª pasada del Kind, ADR-066)
            hueco = self._hueco_liberado(quick_match, player_id, request)
            if hueco is None:
                raise NotQuickMatchParticipantError(
                    "You are not a participant of this quick match."
                )
            exigir_en_juego(quick_match)
            exigir_la_raya(quick_match, request.score)
            hole_score = await guardar_el_golpe(
                self._uow,
                quick_match,
                request.hole_number,
                hueco.participant_id,
                request.score,
                anotado_por=participant_id,
                solo_si_esta_vacio=True,
                por_la_cola=True,
            )

        if hole_score.recorded_by_participant_id != participant_id:
            # No entró (el hoyo ya tenía golpe): a quien ya no está, nada del golpe ajeno
            return HoleScoreResponseDTO(
                hole_number=hole_score.hole_number,
                participant_id=hole_score.participant_id.value,
                score=None,
                recorded_by_participant_id=None,
            )
        return _respuesta(hole_score)

    @staticmethod
    def _exigir_que_anota(
        quick_match: QuickMatch, participant_id: ParticipantId, request: SubmitHoleScoreRequestDTO
    ) -> None:
        """
        Que la vea y anote (ya juega en ella).

        Raises:
            QuickMatchNotFoundError, NotAScorerError
        """
        # Para quien la tiró a su papelera ya no existe, también para anotar (una
        # reabierta vuelve a estar en juego; revisión de seguridad, API #146)
        if quick_match.is_hidden_for(participant_id):
            raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
        # Fuera de juego manda el error de estado (`exigir_en_juego`), como siempre
        if quick_match.status == QuickMatchStatus.IN_PROGRESS and not quick_match.is_scorer(
            participant_id
        ):
            raise NotAScorerError(
                "Only a configured scorer can self-report a hole score. "
                "Ask a scorer to record it for you."
            )

    def _hueco_liberado(
        self, quick_match: QuickMatch, player_id: UserId, request: SubmitHoleScoreRequestDTO
    ) -> QuickMatchParticipant | None:
        """
        El hueco que el creador le liberó, si se anotaba mientras lo ocupaba y el golpe cae en
        su tramo (`ReleasedClaim.tramo`: de ocuparlo a liberarlo, como mucho un hoyo más que
        el último anotado entonces, dentro del margen de la cola). Si no, ninguno.
        """
        hueco = quick_match.slot_released_from(player_id)
        liberado = hueco.released_claim if hueco is not None else None
        if (
            hueco is None
            or liberado is None
            or not liberado.was_scorer
            or request.annotated_at is None
        ):
            return None
        vale = liberado.tramo().admite(
            request.annotated_at, request.hole_number, quick_match.started_at, self._reloj()
        )
        return hueco if vale else None


def _respuesta(hole_score: QuickMatchHoleScore) -> HoleScoreResponseDTO:
    return HoleScoreResponseDTO(
        hole_number=hole_score.hole_number,
        participant_id=hole_score.participant_id.value,
        score=hole_score.score,
        recorded_by_participant_id=hole_score.recorded_by_participant_id.value,
    )
