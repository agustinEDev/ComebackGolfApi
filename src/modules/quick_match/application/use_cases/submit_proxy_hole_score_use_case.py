"""Caso de Uso: Registrar por delegacion el score de otro participante."""

from collections.abc import Callable
from datetime import datetime

from src.modules.quick_match.application.dto.quick_match_dto import (
    HoleScoreResponseDTO,
    SubmitProxyHoleScoreRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotAScorerError,
    QuickMatchNotFoundError,
    TargetParticipantNotFoundError,
)
from src.modules.quick_match.application.services.hora_de_anotar import (
    anotado_antes_del_cambio,
    guardar_el_golpe,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    InvalidHoleScoreViolation,
    InvalidQuickMatchStatusViolation,
    NotAssignedScorerViolation,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.services.scoring_coverage_service import (
    ScoringCoverageService,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class SubmitProxyHoleScoreUseCase:
    """
    Registra el score de un hoyo en nombre de otro participante (invitado o
    registrado no seleccionado como anotador).

    Solo puede hacerlo el anotador al que ese participante le fue asignado
    (segun el reparto calculado por ScoringCoverageService).
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        coverage_service: ScoringCoverageService,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._coverage_service = coverage_service
        # La hora del servidor, para el margen de la cola sin cobertura (ADR-066)
        self._reloj = reloj

    async def execute(self, request: SubmitProxyHoleScoreRequestDTO) -> HoleScoreResponseDTO:
        scorer_id = UserId(request.scorer_user_id)
        scorer_participant_id = ParticipantId(scorer_id.value)
        target_participant_id = ParticipantId(request.target_participant_id)
        quick_match_id = QuickMatchId(request.quick_match_id)

        async with self._uow:
            # Bloqueada, como el golpe propio: el cierre automático puede
            # cancelarla «sin golpes» a la vez (23 oct 2026)
            quick_match = await self._uow.quick_matches.find_by_id_for_update(quick_match_id)
            if not quick_match:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")

            # Para el anotador que la tiró a su papelera ya no existe (una reabierta vuelve
            # a estar en juego; revisión de seguridad, API #146)
            if quick_match.is_hidden_for(scorer_participant_id):
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")

            if quick_match.status != QuickMatchStatus.IN_PROGRESS:
                raise InvalidQuickMatchStatusViolation(
                    "Scores can only be submitted while the quick match is IN_PROGRESS."
                )

            if not quick_match.is_scorer(scorer_participant_id):
                raise NotAScorerError("Only a configured scorer can record scores by proxy.")

            # Lo anotado sin cobertura al hueco antes de que lo ocuparan entra a nombre de
            # quien lo ocupó, si quien lo manda le anotaba entonces (2.ª pasada, ADR-066)
            ocupante = self._ocupante_del_hueco(quick_match, target_participant_id, request)
            if ocupante is None and not quick_match.is_participant(target_participant_id):
                raise TargetParticipantNotFoundError(
                    f"{target_participant_id} is not a participant of this quick match."
                )
            if not self._le_anota(
                quick_match, scorer_participant_id, target_participant_id, ocupante
            ):
                raise NotAssignedScorerViolation(
                    f"{target_participant_id} is not assigned to this scorer."
                )

            if request.score is None and not quick_match.allows_picked_up_holes():
                raise InvalidHoleScoreViolation(
                    "A picked-up hole cannot be recorded in a Medal match: "
                    "stroke play requires holing out on every hole."
                )

            hole_score = await guardar_el_golpe(
                self._uow,
                quick_match_id,
                request.hole_number,
                ocupante.participant_id if ocupante is not None else target_participant_id,
                request.score,
                anotado_por=scorer_participant_id,
                solo_si_esta_vacio=ocupante is not None,
            )

        return HoleScoreResponseDTO(
            hole_number=hole_score.hole_number,
            participant_id=hole_score.participant_id.value,
            score=hole_score.score,
            recorded_by_participant_id=hole_score.recorded_by_participant_id.value,
        )

    def _le_anota(
        self,
        quick_match: QuickMatch,
        scorer: ParticipantId,
        target: ParticipantId,
        ocupante: QuickMatchParticipant | None,
    ) -> bool:
        """
        Si `scorer` anota a `target` según el reparto (`ScoringCoverageService`): el de ahora,
        o, para un golpe al hueco de antes de ocuparlo, el de entonces (ADR-066).
        """
        if ocupante is None:
            jugadores = quick_match.participants
            # Sin quien la tiró: lo suyo pasa a los que la ven, igual que en el detalle
            anotadores = quick_match.active_scorer_ids()
            # Quien ocupó un hueco solo se anota a sí mismo (ADR-066)
            solos = quick_match.claimed_slot_ids()
        else:
            jugadores, anotadores, solos = quick_match.scoring_roster_before_claim(ocupante)
        reparto = self._coverage_service.compute_assignments(
            participants=jugadores,
            scorer_ids=anotadores,
            creator_participant_id=quick_match.creator_participant_id,
            match_format=quick_match.match_format,
            self_scorers=solos,
        )
        return target in reparto.get(scorer, [])

    def _ocupante_del_hueco(
        self,
        quick_match: QuickMatch,
        target_participant_id: ParticipantId,
        request: SubmitProxyHoleScoreRequestDTO,
    ) -> QuickMatchParticipant | None:
        """
        Quien ocupó el hueco al que va el golpe (su id de invitado), si el golpe vale para él
        (`anotado_antes_del_cambio`: antes de ocuparlo, dentro del margen de la cola, no antes
        de empezar). Si no, ninguno: el creador ya no le anota golpes nuevos.
        """
        ocupante = quick_match.claimer_of_slot(target_participant_id)
        if ocupante is None or ocupante.claimed_slot is None:
            return None
        vale = anotado_antes_del_cambio(
            request.annotated_at,
            ocupante.claimed_slot.claimed_at,
            quick_match.started_at,
            self._reloj(),
            # Si otro lo tuvo antes, solo lo anotado tras liberarlo (el hueco era suyo)
            desde=ocupante.claimed_slot.released_before,
        )
        return ocupante if vale else None
