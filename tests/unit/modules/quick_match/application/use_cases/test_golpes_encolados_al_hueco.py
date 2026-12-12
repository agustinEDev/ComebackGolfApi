"""
Golpes anotados sin cobertura a un hueco que alguien ocupa antes de que la cola los envíe
(2.ª pasada del Kind, 12 dic 2026; ADR-066).

La cola de la web manda cada golpe con la hora a la que se anotó en el móvil
(`annotated_at`). Uno dirigido al id viejo del hueco entra como de quien lo ocupó si se
anotó ANTES de ocuparlo y quien lo manda le anotaba entonces; el último que anota gana.

| Caso | Golpe al id viejo del hueco, de quien le anotaba             | Resultado                     |
|------|--------------------------------------------------------------|-------------------------------|
| C1   | anotado antes de ocupar, hoyo sin anotar                     | entra, a nombre del que ocupó |
| C2   | anotado antes de ocupar; el que ocupó ya anotó ese hoyo      | se queda lo del que ocupó     |
|      | después                                                      | (200, sin pisarlo)            |
| C3   | anotado antes de ocupar; el hoyo tenía un golpe más viejo    | entra (es más nuevo)          |
| C4   | anotado DESPUÉS de ocupar                                    | 404 como siempre              |
| C5   | sin `annotated_at` (un envío normal, o una web de antes)     | 404 como siempre              |
| C6   | de quien NO le anotaba (otro anotador)                       | 403                           |
| C7   | a un id que no fue hueco de nadie                            | 404                           |
"""

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.quick_match.application.dto.quick_match_dto import (
    SubmitProxyHoleScoreRequestDTO,
)
from src.modules.quick_match.application.exceptions import TargetParticipantNotFoundError
from src.modules.quick_match.application.use_cases.submit_proxy_hole_score_use_case import (
    SubmitProxyHoleScoreUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    NotAssignedScorerViolation,
)
from src.modules.quick_match.domain.services.scoring_coverage_service import (
    ScoringCoverageService,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from tests.unit.modules.quick_match.conftest import create_golf_course, create_user

pytestmark = pytest.mark.asyncio

ENLACE = uuid4()


async def _escena(qm_uow, golf_course_uow, user_uow, *, con_otro_anotador=False):
    """
    Ana (creadora) con el hueco «Juan» y, si se pide, Berta (otra anotadora con su
    propio invitado). Empezada, y Juan (cuenta) ocupa el hueco en OCUPADO.
    """
    ana = await create_user(user_uow, f"ana_{uuid4().hex[:6]}@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=ana.id,
        golf_course_id=campo.id,
        scoring_format=ScoringFormat.STABLEFORD,
    )
    hueco = QuickMatchParticipant.for_guest("Juan", "Pérez", handicap=18.4, reserved_for_link=True)
    partida.add_participant(hueco)
    # Pepe, un invitado normal (no hueco), lo anota Ana
    pepe = QuickMatchParticipant.for_guest("Pepe", "López", handicap=20.0)
    partida.add_participant(pepe)
    berta = None
    anotadores = [partida.creator_participant_id]
    if con_otro_anotador:
        berta = await create_user(user_uow, f"berta_{uuid4().hex[:6]}@test.com")
        partida.add_participant(QuickMatchParticipant.for_user(berta.id))
        anotadores.append(ParticipantId(berta.id.value))
    partida.start(anotadores)
    juan = UserId(uuid4())
    ocupado = ahora_utc_sin_zona()
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ocupado)
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return SimpleNamespace(
        partida=partida,
        ana=ana.id,
        berta=berta,
        hueco=hueco.participant_id,
        juan=juan,
        ocupado=ocupado,
        pepe=pepe.participant_id,
    )


def _envia(qm_uow, e, quien: UserId, objetivo: ParticipantId, golpes=5, anotado=None):
    return SubmitProxyHoleScoreUseCase(qm_uow, ScoringCoverageService()).execute(
        SubmitProxyHoleScoreRequestDTO(
            quick_match_id=e.partida.id.value,
            scorer_user_id=quien.value,
            target_participant_id=objetivo.value,
            hole_number=1,
            score=golpes,
            annotated_at=anotado,
        )
    )


async def _golpe_de(qm_uow, e, participante: ParticipantId):
    async with qm_uow:
        return await qm_uow.quick_match_hole_scores.find_by_match_hole_and_participant(
            e.partida.id, 1, participante
        )


async def test_c1_a_queued_score_from_before_the_claim_goes_to_the_claimer(
    qm_uow, golf_course_uow, user_uow
):
    """C1. Given Juan ocupó el hueco / When llega el golpe de Ana anotado antes / Then es de Juan."""
    e = await _escena(qm_uow, golf_course_uow, user_uow)

    respuesta = await _envia(
        qm_uow, e, e.ana, e.hueco, golpes=6, anotado=e.ocupado - timedelta(minutes=3)
    )

    juan = ParticipantId(e.juan.value)
    assert respuesta.participant_id == juan.value and respuesta.score == 6
    golpe = await _golpe_de(qm_uow, e, juan)
    assert golpe.score == 6
    assert golpe.recorded_by_participant_id == e.partida.creator_participant_id


async def test_c2_the_claimer_scoring_later_wins(qm_uow, golf_course_uow, user_uow):
    """C2. Given Juan anotó el hoyo tras ocupar / When llega el de Ana de antes / Then gana Juan."""
    e = await _escena(qm_uow, golf_course_uow, user_uow)
    juan = ParticipantId(e.juan.value)
    async with qm_uow:
        await qm_uow.quick_match_hole_scores.add(
            QuickMatchHoleScore.create(
                id=QuickMatchHoleScoreId.generate(),
                quick_match_id=e.partida.id,
                hole_number=1,
                participant_id=juan,
                score=4,
                recorded_by_participant_id=juan,
            )
        )

    respuesta = await _envia(
        qm_uow, e, e.ana, e.hueco, golpes=7, anotado=e.ocupado - timedelta(minutes=3)
    )

    assert (respuesta.participant_id, respuesta.score) == (juan.value, 4)
    assert (await _golpe_de(qm_uow, e, juan)).score == 4


async def test_c3_an_older_score_on_the_hole_is_replaced(qm_uow, golf_course_uow, user_uow):
    """C3. Given un golpe del hoyo más viejo (pasó con el hueco) / When llega el de Ana / Then entra."""
    e = await _escena(qm_uow, golf_course_uow, user_uow)
    juan = ParticipantId(e.juan.value)
    viejo = QuickMatchHoleScore.create(
        id=QuickMatchHoleScoreId.generate(),
        quick_match_id=e.partida.id,
        hole_number=1,
        participant_id=juan,
        score=9,
        recorded_by_participant_id=e.partida.creator_participant_id,
    )
    viejo._updated_at = e.ocupado - timedelta(minutes=10)
    async with qm_uow:
        await qm_uow.quick_match_hole_scores.add(viejo)

    await _envia(qm_uow, e, e.ana, e.hueco, golpes=5, anotado=e.ocupado - timedelta(minutes=3))

    assert (await _golpe_de(qm_uow, e, juan)).score == 5


@pytest.mark.parametrize("anotado", ["despues", None])
async def test_c4_c5_after_the_claim_or_without_a_time_it_is_not_found(
    qm_uow, golf_course_uow, user_uow, anotado
):
    """C4, C5. Given anotado tras ocupar, o sin hora / Then 404: el creador ya no le anota."""
    e = await _escena(qm_uow, golf_course_uow, user_uow)
    cuando = e.ocupado + timedelta(seconds=1) if anotado == "despues" else None

    with pytest.raises(TargetParticipantNotFoundError):
        await _envia(qm_uow, e, e.ana, e.hueco, anotado=cuando)

    assert await _golpe_de(qm_uow, e, ParticipantId(e.juan.value)) is None


async def test_c6_from_a_scorer_who_did_not_score_the_slot_is_forbidden(
    qm_uow, golf_course_uow, user_uow
):
    """C6. Given Berta, otra anotadora a la que no tocaba el hueco / Then 403."""
    e = await _escena(qm_uow, golf_course_uow, user_uow, con_otro_anotador=True)

    with pytest.raises(NotAssignedScorerViolation):
        await _envia(qm_uow, e, e.berta.id, e.hueco, anotado=e.ocupado - timedelta(minutes=3))


async def test_c7_an_id_that_was_never_a_slot_is_not_found(qm_uow, golf_course_uow, user_uow):
    """C7. Given un id que no fue hueco de nadie / Then 404, aunque traiga hora."""
    e = await _escena(qm_uow, golf_course_uow, user_uow)

    with pytest.raises(TargetParticipantNotFoundError):
        await _envia(
            qm_uow, e, e.ana, ParticipantId(uuid4()), anotado=e.ocupado - timedelta(minutes=3)
        )


@pytest.mark.parametrize("anotado", ["vieja", None])
async def test_c8_a_regular_guest_keeps_last_arrival_wins(
    qm_uow, golf_course_uow, user_uow, anotado
):
    """
    C8. Given un invitado normal (no hueco) con su golpe del hoyo ya anotado
    When Ana le manda otro, con una hora de anotar más vieja que ese golpe o sin hora
    Then lo pisa, como siempre: la regla del último que anota es solo la del hueco ocupado
    """
    e = await _escena(qm_uow, golf_course_uow, user_uow)
    await _envia(qm_uow, e, e.ana, e.pepe, golpes=4)
    cuando = e.ocupado - timedelta(days=1) if anotado == "vieja" else None

    respuesta = await _envia(qm_uow, e, e.ana, e.pepe, golpes=8, anotado=cuando)

    assert respuesta.score == 8
    assert (await _golpe_de(qm_uow, e, e.pepe)).score == 8
