"""
Guardar el golpe de un hoyo de una partida rápida, también el que llega de la cola sin
cobertura tras un cambio de manos del hueco (ADR-066; la regla, en
`domain/services/cola_sin_cobertura.py`), y las comprobaciones del golpe en sí.
"""

import logging
from dataclasses import dataclass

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
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus

logger = logging.getLogger(__name__)


def exigir_en_juego(quick_match: QuickMatch) -> None:
    """
    Raises:
        InvalidQuickMatchStatusViolation: Si no está en juego
    """
    if quick_match.status != QuickMatchStatus.IN_PROGRESS:
        raise InvalidQuickMatchStatusViolation(
            "Scores can only be submitted while the quick match is IN_PROGRESS."
        )


def exigir_la_raya(quick_match: QuickMatch, score: int | None) -> None:
    """
    Raises:
        InvalidHoleScoreViolation: La raya (bola recogida) en un Medal
    """
    if score is None and not quick_match.allows_picked_up_holes():
        raise InvalidHoleScoreViolation(
            "A picked-up hole cannot be recorded in a Medal match: "
            "stroke play requires holing out on every hole."
        )


@dataclass(frozen=True)
class GolpeGuardado:
    """El golpe del hoyo y si se escribió ahora (`entro`), o se quedó el que había."""

    golpe: QuickMatchHoleScore
    entro: bool


async def guardar_el_golpe(
    uow: QuickMatchUnitOfWorkInterface,
    quick_match: QuickMatch,
    hole_number: int,
    objetivo: ParticipantId,
    score: int | None,
    anotado_por: ParticipantId,
    solo_si_esta_vacio: bool = False,
    por_la_cola: bool = False,
) -> GolpeGuardado:
    """
    Con el uow abierto: crea o pisa el golpe del hoyo. Con `solo_si_esta_vacio` (lo de la cola
    tras un cambio de manos, o anotado antes del último cambio), solo rellena un hoyo sin
    golpe: nunca pisa uno que ya haya, aunque sea más viejo. Entonces se devuelve el que había,
    sin escribir (`entro` falso), y quien llama decide qué contesta. `anotado_por` puede ser alguien que ya no está en la
    partida (quien ocupaba el hueco que se liberó). `por_la_cola`: deja constancia (ids).
    """
    repo = uow.quick_match_hole_scores
    golpe = await repo.find_by_match_hole_and_participant(quick_match.id, hole_number, objetivo)
    if golpe is not None and solo_si_esta_vacio:
        return GolpeGuardado(golpe, entro=False)
    if golpe is None:
        golpe = QuickMatchHoleScore.create(
            id=QuickMatchHoleScoreId.generate(),
            quick_match_id=quick_match.id,
            hole_number=hole_number,
            participant_id=objetivo,
            score=score,
            recorded_by_participant_id=anotado_por,
        )
        await repo.add(golpe)
    else:
        golpe.update_score(score, recorded_by_participant_id=anotado_por)
        await repo.update(golpe)
    if por_la_cola:
        # Auditoría (A09): solo ids
        logger.info(
            "Quick match %s: queued score for hole %s of %s by %s accepted after a slot hand-over",
            quick_match.id.value,
            hole_number,
            objetivo.value,
            anotado_por.value,
        )
    return GolpeGuardado(golpe, entro=True)
