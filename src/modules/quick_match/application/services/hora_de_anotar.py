"""
La cola sin cobertura contra un hueco que cambia de manos (ADR-066): la hora a la que se anotó
un golpe en el móvil (`annotated_at`), sus límites y el guardado del golpe.

`annotated_at` lo pone el cliente. Se compara con horas del servidor (cuándo se ocupó o se
liberó el hueco, cuándo empezó la partida, el golpe que ya hay): un móvil con el reloj mal
puede ganar o perder por unos minutos. Lo acotan el margen de la cola (la petición llega como
mucho 6 h después de ocupar o liberar) y que no sea anterior al inicio de la partida
(decisión del dueño, 12 dic 2026). Del futuro no puede venir: tiene que ser anterior al
cambio, que ya pasó cuando llega la petición. Un margen de segundos en el corte no arreglaría
un reloj desfasado minutos, así que no se pone.
"""

from datetime import UTC, datetime, timedelta

from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId

# Hasta cuándo, tras ocupar o liberar, llega lo que esperaba en la cola (hora del servidor)
MARGEN_DE_LA_COLA = timedelta(hours=6)


def en_utc_sin_zona(anotado: datetime) -> datetime:
    """En UTC y sin zona, como las horas del servidor; sin zona, ya lo es."""
    if anotado.tzinfo is None:
        return anotado
    return anotado.astimezone(UTC).replace(tzinfo=None)


def anotado_antes_del_cambio(
    anotado: datetime | None,
    cambio: datetime | None,
    empezada: datetime | None,
    ahora: datetime,
) -> bool:
    """
    Si un golpe que esperaba en la cola vale para el hueco que cambió de manos en `cambio`
    (ocupar o liberar, hora del servidor): trae su hora; se anotó antes del cambio o justo
    entonces y no antes de empezar la partida; y la petición llega dentro del margen de la
    cola. Si falta alguna hora, no.
    """
    if anotado is None or cambio is None or empezada is None:
        return False
    return empezada <= en_utc_sin_zona(anotado) <= cambio and ahora <= cambio + MARGEN_DE_LA_COLA


async def guardar_el_golpe(
    uow: QuickMatchUnitOfWorkInterface,
    quick_match_id: QuickMatchId,
    hole_number: int,
    objetivo: ParticipantId,
    score: int | None,
    anotado_por: ParticipantId,
    llega_tarde: datetime | None = None,
) -> QuickMatchHoleScore:
    """
    Con el uow abierto: crea o pisa el golpe del hoyo. Con `llega_tarde` (la hora de la
    cola, en un hueco que cambió de manos), gana el último que anota: si el que hay es
    posterior, se queda ese y se devuelve (quien llama contesta 200 con él, y la cola lo
    descarta). `anotado_por` puede ser alguien que ya no está en la partida (quien ocupaba
    el hueco que se liberó).
    """
    repo = uow.quick_match_hole_scores
    golpe = await repo.find_by_match_hole_and_participant(quick_match_id, hole_number, objetivo)
    if golpe is None:
        golpe = QuickMatchHoleScore.create(
            id=QuickMatchHoleScoreId.generate(),
            quick_match_id=quick_match_id,
            hole_number=hole_number,
            participant_id=objetivo,
            score=score,
            recorded_by_participant_id=anotado_por,
        )
        await repo.add(golpe)
        return golpe
    if llega_tarde is not None and golpe.updated_at > en_utc_sin_zona(llega_tarde):
        return golpe
    golpe.update_score(score, recorded_by_participant_id=anotado_por)
    await repo.update(golpe)
    return golpe
