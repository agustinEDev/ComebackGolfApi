"""Caso de Uso: Registrar/actualizar el score propio de un hoyo (anotadores)."""

from datetime import datetime
from typing import cast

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
    en_utc_sin_zona,
    gana_el_que_hay,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    InvalidHoleScoreViolation,
    InvalidQuickMatchStatusViolation,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.domain.value_objects.user_id import UserId


class SubmitQuickMatchHoleScoreUseCase:
    """
    Registra o actualiza el score propio de un jugador para un hoyo.

    Modelo simple (v1): sin validacion dual jugador/marcador. Solo un anotador
    configurado (`scorer_ids`) puede registrar su propio score, y solo
    mientras la partida esta IN_PROGRESS. Para registrar el score de otro
    participante (invitado o no anotador), usar SubmitProxyHoleScoreUseCase.
    """

    def __init__(self, uow: QuickMatchUnitOfWorkInterface):
        self._uow = uow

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
            if hueco is not None:
                return await self._en_el_hueco(quick_match, hueco, participant_id, request)
            if not quick_match.is_participant(participant_id):
                raise NotQuickMatchParticipantError(
                    "You are not a participant of this quick match."
                )

            # Para quien la tiró a su papelera ya no existe, también para anotar (una
            # reabierta vuelve a estar en juego; revisión de seguridad, API #146)
            if quick_match.is_hidden_for(participant_id):
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")

            if quick_match.status != QuickMatchStatus.IN_PROGRESS:
                raise InvalidQuickMatchStatusViolation(
                    "Scores can only be submitted while the quick match is IN_PROGRESS."
                )

            if not quick_match.is_scorer(participant_id):
                raise NotAScorerError(
                    "Only a configured scorer can self-report a hole score. "
                    "Ask a scorer to record it for you."
                )

            if request.score is None and not quick_match.allows_picked_up_holes():
                raise InvalidHoleScoreViolation(
                    "A picked-up hole cannot be recorded in a Medal match: "
                    "stroke play requires holing out on every hole."
                )

            existing = await self._uow.quick_match_hole_scores.find_by_match_hole_and_participant(
                quick_match_id, request.hole_number, participant_id
            )

            if existing:
                existing.update_score(request.score, recorded_by_participant_id=participant_id)
                await self._uow.quick_match_hole_scores.update(existing)
                hole_score = existing
            else:
                hole_score = QuickMatchHoleScore.create(
                    id=QuickMatchHoleScoreId.generate(),
                    quick_match_id=quick_match_id,
                    hole_number=request.hole_number,
                    participant_id=participant_id,
                    score=request.score,
                    recorded_by_participant_id=participant_id,
                )
                await self._uow.quick_match_hole_scores.add(hole_score)

        return HoleScoreResponseDTO(
            hole_number=hole_score.hole_number,
            participant_id=hole_score.participant_id.value,
            score=hole_score.score,
            recorded_by_participant_id=hole_score.recorded_by_participant_id.value,
        )

    @staticmethod
    def _hueco_liberado(
        quick_match: QuickMatch, player_id: UserId, request: SubmitHoleScoreRequestDTO
    ) -> QuickMatchParticipant | None:
        """
        El hueco que el creador le liberó, si el golpe se anotó (`annotated_at`, la hora de
        la cola) antes de liberarlo o justo entonces. Sin hora, o después, ninguno: ya no
        anota en esa partida.
        """
        hueco = quick_match.slot_released_from(player_id)
        if hueco is None or hueco.released_claim is None or request.annotated_at is None:
            return None
        liberado = hueco.released_claim.released_at
        return hueco if en_utc_sin_zona(request.annotated_at) <= liberado else None

    async def _en_el_hueco(
        self,
        quick_match: QuickMatch,
        hueco: QuickMatchParticipant,
        participant_id: ParticipantId,
        request: SubmitHoleScoreRequestDTO,
    ) -> HoleScoreResponseDTO:
        """Con el uow abierto: su golpe, en el hueco, salvo que haya uno posterior."""
        if quick_match.status != QuickMatchStatus.IN_PROGRESS:
            raise InvalidQuickMatchStatusViolation(
                "Scores can only be submitted while the quick match is IN_PROGRESS."
            )
        if request.score is None and not quick_match.allows_picked_up_holes():
            raise InvalidHoleScoreViolation(
                "A picked-up hole cannot be recorded in a Medal match: "
                "stroke play requires holing out on every hole."
            )
        repo = self._uow.quick_match_hole_scores
        golpe = await repo.find_by_match_hole_and_participant(
            quick_match.id, request.hole_number, hueco.participant_id
        )
        if golpe is None:
            golpe = QuickMatchHoleScore.create(
                id=QuickMatchHoleScoreId.generate(),
                quick_match_id=quick_match.id,
                hole_number=request.hole_number,
                participant_id=hueco.participant_id,
                score=request.score,
                recorded_by_participant_id=participant_id,
            )
            await repo.add(golpe)
        elif not gana_el_que_hay(golpe, cast(datetime, request.annotated_at)):
            golpe.update_score(request.score, recorded_by_participant_id=participant_id)
            await repo.update(golpe)
        return HoleScoreResponseDTO(
            hole_number=golpe.hole_number,
            participant_id=golpe.participant_id.value,
            score=golpe.score,
            recorded_by_participant_id=golpe.recorded_by_participant_id.value,
        )
