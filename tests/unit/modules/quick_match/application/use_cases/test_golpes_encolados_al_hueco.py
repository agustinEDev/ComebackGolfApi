"""
Golpes anotados sin cobertura a un hueco que alguien ocupa antes de que la cola los envíe
(2.ª pasada del Kind, 12 dic 2026; ADR-066).

La cola de la web manda cada golpe con la hora a la que se anotó en el móvil
(`annotated_at`). Uno dirigido al id viejo del hueco entra como de quien lo ocupó si se
anotó ANTES de ocuparlo y quien lo manda le anotaba entonces. Tras un cambio de manos solo
rellena hoyos vacíos: si el hoyo ya tiene golpe, 200 con el que había por delegación (el
cliente compara) y, a un liberado, 409 HOLE_ALREADY_SCORED.

| Caso | Golpe al id viejo del hueco, de quien le anotaba             | Resultado                     |
|------|--------------------------------------------------------------|-------------------------------|
| C1   | anotado antes de ocupar, hoyo sin anotar                     | entra, a nombre del que ocupó |
| C2   | anotado antes de ocupar; el que ocupó ya anotó ese hoyo      | se queda lo del que ocupó     |
|      | después                                                      | (200, sin pisarlo)            |
| C3   | anotado antes de ocupar; el hoyo tenía un golpe más viejo    | se queda el que había (200)   |
| C4   | anotado DESPUÉS de ocupar                                    | 404 como siempre              |
| C5   | sin `annotated_at` (un envío normal, o una web de antes)     | 404 como siempre              |
| C6   | de quien NO le anotaba (otro anotador)                       | 403                           |
| C7   | a un id que no fue hueco de nadie                            | 404                           |
"""

from datetime import UTC, timedelta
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


async def _escena(
    qm_uow,
    golf_course_uow,
    user_uow,
    *,
    con_otro_anotador=False,
    formato=ScoringFormat.STABLEFORD,
    pepe_primero=False,
):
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
        scoring_format=formato,
    )
    hueco = QuickMatchParticipant.for_guest("Juan", "Pérez", handicap=18.4, reserved_for_link=True)
    # Pepe, un invitado normal (no hueco), lo anota Ana
    pepe = QuickMatchParticipant.for_guest("Pepe", "López", handicap=20.0)
    for invitado in (pepe, hueco) if pepe_primero else (hueco, pepe):
        partida.add_participant(invitado)
    berta = None
    anotadores = [partida.creator_participant_id]
    if con_otro_anotador:
        berta = await create_user(user_uow, f"berta_{uuid4().hex[:6]}@test.com")
        partida.add_participant(QuickMatchParticipant.for_user(berta.id))
        anotadores.append(ParticipantId(berta.id.value))
    partida.start(anotadores)
    juan = UserId(uuid4())
    ocupado = ahora_utc_sin_zona()
    # Empezó dos horas antes: lo anotado en la cola tiene que ser de después de empezar
    partida._started_at = ocupado - timedelta(hours=2)
    # Ana anotaba el hueco al ocuparlo (el reparto de ese momento)
    partida.claim_slot(
        hueco.participant_id, juan, ENLACE, ocupado, covered_by=partida.creator_participant_id
    )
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


def _envia(qm_uow, e, quien: UserId, objetivo: ParticipantId, golpes=5, anotado=None, ahora=None):
    """El golpe por delegación; el servidor lo recibe en `ahora` (un minuto tras ocupar)."""
    servidor = ahora or e.ocupado + timedelta(minutes=1)
    anotado = _con_zona(anotado)
    return SubmitProxyHoleScoreUseCase(
        qm_uow, ScoringCoverageService(), reloj=lambda: servidor
    ).execute(
        SubmitProxyHoleScoreRequestDTO(
            quick_match_id=e.partida.id.value,
            scorer_user_id=quien.value,
            target_participant_id=objetivo.value,
            hole_number=1,
            score=golpes,
            annotated_at=anotado,
        )
    )


def _con_zona(anotado):
    """La hora de la cola, en UTC con su zona (sin zona, el cuerpo da 422)."""
    return (
        anotado.replace(tzinfo=UTC) if anotado is not None and anotado.tzinfo is None else anotado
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


async def test_c3_even_an_older_score_on_the_hole_is_kept(qm_uow, golf_course_uow, user_uow):
    """C3. Given un golpe del hoyo, aunque más viejo / When llega el de Ana / Then se queda el que había."""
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

    respuesta = await _envia(
        qm_uow, e, e.ana, e.hueco, golpes=5, anotado=e.ocupado - timedelta(minutes=3)
    )

    # La cola tras un cambio de manos solo rellena hoyos vacíos (decisión conservadora)
    assert respuesta.score == 9
    assert (await _golpe_de(qm_uow, e, juan)).score == 9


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
    Then lo pisa, como siempre: «solo rellena vacíos» es solo lo del hueco que cambió de manos
    """
    e = await _escena(qm_uow, golf_course_uow, user_uow)
    await _envia(qm_uow, e, e.ana, e.pepe, golpes=4)
    cuando = e.ocupado - timedelta(days=1) if anotado == "vieja" else None

    respuesta = await _envia(qm_uow, e, e.ana, e.pepe, golpes=8, anotado=cuando)

    assert respuesta.score == 8
    assert (await _golpe_de(qm_uow, e, e.pepe)).score == 8


# --- El caso inverso: quien ocupó anota sin cobertura y el creador libera el hueco ------
#
# | Caso | Golpe propio de Juan (ya liberado), con su hora de anotar     | Resultado              |
# |------|---------------------------------------------------------------|------------------------|
# | L1   | anotado antes de liberar, hoyo sin anotar                     | entra, en el hueco     |
# | L2   | anotado antes de liberar; el hueco tiene un golpe posterior   | 409, se queda el otro  |
# | L3   | anotado DESPUÉS de liberar, o sin hora                        | el rechazo de siempre  |
# | L4   | de otra cuenta que nunca ocupó el hueco                       | el rechazo de siempre  |


def _anota_lo_suyo(qm_uow, e, quien: UserId, golpes=5, anotado=None, ahora=None):
    """Su golpe; el servidor lo recibe en `ahora` (un minuto tras liberar)."""
    servidor = ahora or e.liberado + timedelta(minutes=1)
    anotado = _con_zona(anotado)
    from src.modules.quick_match.application.dto.quick_match_dto import (
        SubmitHoleScoreRequestDTO,
    )
    from src.modules.quick_match.application.use_cases.submit_hole_score_use_case import (
        SubmitQuickMatchHoleScoreUseCase,
    )

    return SubmitQuickMatchHoleScoreUseCase(qm_uow, reloj=lambda: servidor).execute(
        SubmitHoleScoreRequestDTO(
            quick_match_id=e.partida.id.value,
            player_user_id=quien.value,
            hole_number=1,
            score=golpes,
            annotated_at=anotado,
        )
    )


async def _liberado(qm_uow, golf_course_uow, user_uow):
    """La escena, y el creador libera a Juan del hueco en LIBERADO."""
    e = await _escena(qm_uow, golf_course_uow, user_uow)
    e.liberado = e.ocupado + timedelta(minutes=30)
    e.partida.release_slot(ParticipantId(e.juan.value), e.liberado)
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)
    return e


async def test_l1_a_score_queued_before_the_release_lands_on_the_slot(
    qm_uow, golf_course_uow, user_uow
):
    """L1. Given Juan liberado / When llega su golpe anotado antes / Then entra en el hueco."""
    e = await _liberado(qm_uow, golf_course_uow, user_uow)

    respuesta = await _anota_lo_suyo(
        qm_uow, e, e.juan, golpes=6, anotado=e.liberado - timedelta(minutes=5)
    )

    assert (respuesta.participant_id, respuesta.score) == (e.hueco.value, 6)
    golpe = await _golpe_de(qm_uow, e, e.hueco)
    assert golpe.score == 6
    assert golpe.recorded_by_participant_id == ParticipantId(e.juan.value)


async def test_l2_a_later_score_on_the_slot_wins(qm_uow, golf_course_uow, user_uow):
    """
    L2. Given el creador anotó el hueco tras liberar / When llega el de Juan / Then se queda el de
    Ana, y a Juan (que ya no está) 409 HOLE_ALREADY_SCORED, sin datos del golpe ajeno
    """
    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    de_ana = QuickMatchHoleScore.create(
        id=QuickMatchHoleScoreId.generate(),
        quick_match_id=e.partida.id,
        hole_number=1,
        participant_id=e.hueco,
        score=4,
        recorded_by_participant_id=e.partida.creator_participant_id,
    )
    de_ana._updated_at = e.liberado + timedelta(minutes=1)
    async with qm_uow:
        await qm_uow.quick_match_hole_scores.add(de_ana)

    from src.modules.quick_match.domain.exceptions.quick_match_violations import (
        HoleAlreadyScoredViolation,
    )

    with pytest.raises(HoleAlreadyScoredViolation):
        await _anota_lo_suyo(qm_uow, e, e.juan, golpes=7, anotado=e.liberado - timedelta(minutes=5))

    assert (await _golpe_de(qm_uow, e, e.hueco)).score == 4


@pytest.mark.parametrize("anotado", ["despues", None])
async def test_l3_after_the_release_or_without_a_time_it_is_rejected(
    qm_uow, golf_course_uow, user_uow, anotado
):
    """L3. Given anotado tras liberar, o sin hora / Then el rechazo de siempre, sin golpe."""
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    cuando = e.liberado + timedelta(seconds=1) if anotado == "despues" else None

    with pytest.raises(NotQuickMatchParticipantError):
        await _anota_lo_suyo(qm_uow, e, e.juan, anotado=cuando)

    assert await _golpe_de(qm_uow, e, e.hueco) is None


async def test_l4_another_account_cannot_use_the_slot(qm_uow, golf_course_uow, user_uow):
    """L4. Given otra cuenta que nunca ocupó el hueco / Then el rechazo de siempre."""
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _liberado(qm_uow, golf_course_uow, user_uow)

    with pytest.raises(NotQuickMatchParticipantError):
        await _anota_lo_suyo(qm_uow, e, UserId(uuid4()), anotado=e.liberado - timedelta(minutes=5))


async def test_l5_even_an_older_score_on_the_slot_is_kept(qm_uow, golf_course_uow, user_uow):
    """
    L5. Given un golpe del hueco, aunque más viejo / When llega el de Juan / Then se queda: tras
    un cambio de manos la cola solo rellena hoyos vacíos; a Juan, 409 HOLE_ALREADY_SCORED
    """
    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    viejo = QuickMatchHoleScore.create(
        id=QuickMatchHoleScoreId.generate(),
        quick_match_id=e.partida.id,
        hole_number=1,
        participant_id=e.hueco,
        score=9,
        recorded_by_participant_id=e.partida.creator_participant_id,
    )
    viejo._updated_at = e.liberado - timedelta(minutes=20)
    async with qm_uow:
        await qm_uow.quick_match_hole_scores.add(viejo)

    from src.modules.quick_match.domain.exceptions.quick_match_violations import (
        HoleAlreadyScoredViolation,
    )

    with pytest.raises(HoleAlreadyScoredViolation) as error:
        await _anota_lo_suyo(qm_uow, e, e.juan, golpes=5, anotado=e.liberado - timedelta(minutes=5))

    golpe = await _golpe_de(qm_uow, e, e.hueco)
    assert error.value.error_code == "HOLE_ALREADY_SCORED"
    assert (golpe.score, golpe.recorded_by_participant_id) == (9, e.partida.creator_participant_id)


async def test_l6_once_someone_else_claims_the_slot_it_is_rejected(
    qm_uow, golf_course_uow, user_uow
):
    """L6. Given Juan liberado y Carla ocupa luego el hueco / When llega lo de Juan / Then rechazo."""
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    carla = UserId(uuid4())
    e.partida.claim_slot(e.hueco, carla, ENLACE, e.liberado + timedelta(minutes=1))
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)

    with pytest.raises(NotQuickMatchParticipantError):
        await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.liberado - timedelta(minutes=5))

    assert await _golpe_de(qm_uow, e, ParticipantId(carla.value)) is None


async def test_l7_after_finishing_it_is_rejected_like_any_score(qm_uow, golf_course_uow, user_uow):
    """L7. Given Juan liberado y la partida ya terminada / When llega lo suyo de antes / Then estado."""
    from src.modules.quick_match.domain.exceptions.quick_match_violations import (
        InvalidQuickMatchStatusViolation,
    )

    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    e.partida.complete(e.liberado + timedelta(minutes=1))
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)

    with pytest.raises(InvalidQuickMatchStatusViolation):
        await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.liberado - timedelta(minutes=5))


# --- Los límites de la hora de la cola (decisión del dueño, 12 dic 2026) ------------------
#
# | Caso | Hora de anotar / hora de la petición                          | Resultado             |
# |------|---------------------------------------------------------------|-----------------------|
# | B1   | la petición a las 6 h justas del cambio; a las 6 h + 1 s       | entra; rechazo        |
# | B2   | anotado antes de empezar la partida                           | rechazo               |
# | B3   | anotado justo en el cambio (`<=`); un microsegundo después    | entra; rechazo        |
# | B4   | con zona `+01:00` (la misma hora) y sin zona (UTC)            | entra                 |
# | B5   | tras liberar, quien no se anotaba mientras lo ocupaba         | rechazo               |
# | B6   | al hueco ocupado, la raya en un Medal                          | el rechazo de la raya |


@pytest.mark.parametrize(
    ("tras", "entra"), [(timedelta(hours=6), True), (timedelta(hours=6, seconds=1), False)]
)
async def test_b1_the_queue_margin_is_six_hours_in_both_paths(
    qm_uow, golf_course_uow, user_uow, tras, entra
):
    """B1. Given la petición a las 6 h del cambio, o 6 h + 1 s / Then entra, o el rechazo de siempre."""
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    antes_de_ocupar = e.ocupado - timedelta(minutes=3)
    antes_de_liberar = e.liberado - timedelta(minutes=3)

    if entra:
        await _envia(qm_uow, e, e.ana, e.pepe, golpes=4)  # nada que ver con el hueco
        suyo = await _anota_lo_suyo(
            qm_uow, e, e.juan, anotado=antes_de_liberar, ahora=e.liberado + tras
        )
        assert suyo.participant_id == e.hueco.value
    else:
        with pytest.raises(NotQuickMatchParticipantError):
            await _anota_lo_suyo(
                qm_uow, e, e.juan, anotado=antes_de_liberar, ahora=e.liberado + tras
            )
    otra = await _escena(qm_uow, golf_course_uow, user_uow)
    if entra:
        respuesta = await _envia(
            qm_uow, otra, otra.ana, otra.hueco, anotado=antes_de_ocupar, ahora=otra.ocupado + tras
        )
        assert respuesta.participant_id == otra.juan.value
    else:
        with pytest.raises(TargetParticipantNotFoundError):
            await _envia(
                qm_uow,
                otra,
                otra.ana,
                otra.hueco,
                anotado=otra.ocupado - timedelta(minutes=3),
                ahora=otra.ocupado + tras,
            )


async def test_b2_annotated_before_the_match_started_is_rejected(qm_uow, golf_course_uow, user_uow):
    """B2. Given anotado antes de empezar la partida / Then el rechazo de siempre, en los dos."""
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    antes_de_empezar = e.partida.started_at - timedelta(seconds=1)

    with pytest.raises(NotQuickMatchParticipantError):
        await _anota_lo_suyo(qm_uow, e, e.juan, anotado=antes_de_empezar)
    otra = await _escena(qm_uow, golf_course_uow, user_uow)
    with pytest.raises(TargetParticipantNotFoundError):
        await _envia(
            qm_uow,
            otra,
            otra.ana,
            otra.hueco,
            anotado=otra.partida.started_at - timedelta(seconds=1),
        )
    # Justo al empezar, sí
    entra = await _envia(qm_uow, otra, otra.ana, otra.hueco, anotado=otra.partida.started_at)
    assert entra.participant_id == otra.juan.value


async def test_b3_the_cut_is_inclusive_in_both_paths(qm_uow, golf_course_uow, user_uow):
    """B3. Given anotado justo en el cambio, o un microsegundo después / Then entra; rechazo."""
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    suyo = await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.liberado)
    assert suyo.participant_id == e.hueco.value
    with pytest.raises(NotQuickMatchParticipantError):
        await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.liberado + timedelta(microseconds=1))

    otra = await _escena(qm_uow, golf_course_uow, user_uow)
    justo = await _envia(qm_uow, otra, otra.ana, otra.hueco, anotado=otra.ocupado)
    assert justo.participant_id == otra.juan.value
    with pytest.raises(TargetParticipantNotFoundError):
        await _envia(
            qm_uow, otra, otra.ana, otra.hueco, anotado=otra.ocupado + timedelta(microseconds=1)
        )


async def test_b4_a_time_with_zone_is_converted_and_without_zone_is_invalid(
    qm_uow, golf_course_uow, user_uow
):
    """B4. Given la hora con zona +01:00 (un minuto antes de ocupar) / Then entra; sin zona, inválida."""
    from datetime import timezone

    from pydantic import ValidationError

    e = await _escena(qm_uow, golf_course_uow, user_uow)
    madrid = timezone(timedelta(hours=1))
    con_zona = (e.ocupado - timedelta(minutes=1)).replace(tzinfo=UTC).astimezone(madrid)
    # Con zona, la hora local es una hora más: sin convertirla, caería después de ocupar
    assert con_zona.replace(tzinfo=None) > e.ocupado

    respuesta = await _envia(qm_uow, e, e.ana, e.hueco, anotado=con_zona)

    assert respuesta.participant_id == e.juan.value
    from src.modules.quick_match.application.dto.quick_match_dto import (
        SubmitHoleScoreRequestDTO,
    )

    with pytest.raises(ValidationError):
        SubmitHoleScoreRequestDTO(
            quick_match_id=e.partida.id.value,
            player_user_id=e.juan.value,
            hole_number=1,
            score=5,
            annotated_at=e.ocupado - timedelta(minutes=1),
        )
    with pytest.raises(ValidationError):
        SubmitProxyHoleScoreRequestDTO(
            quick_match_id=e.partida.id.value,
            scorer_user_id=e.ana.value,
            target_participant_id=e.hueco.value,
            hole_number=1,
            score=5,
            annotated_at=e.ocupado - timedelta(minutes=1),
        )


async def test_b5_after_the_release_only_if_he_was_scoring(qm_uow, golf_course_uow, user_uow):
    """B5. Given Juan no se anotaba mientras ocupaba el hueco / Then su cola no entra al liberar."""
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _escena(qm_uow, golf_course_uow, user_uow)
    juan = ParticipantId(e.juan.value)
    e.partida._scorer_ids = [s for s in e.partida._scorer_ids if s != juan]
    e.liberado = e.ocupado + timedelta(minutes=30)
    e.partida.release_slot(juan, e.liberado)
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)

    assert e.partida.find_participant(e.hueco).released_claim.was_scorer is False
    with pytest.raises(NotQuickMatchParticipantError):
        await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.liberado - timedelta(minutes=3))


async def test_b6_a_picked_up_hole_to_the_claimed_slot_in_a_medal_is_rejected(
    qm_uow, golf_course_uow, user_uow
):
    """B6. Given un Medal / When llega a un hueco ocupado una raya de antes / Then el rechazo de la raya."""
    from src.modules.quick_match.domain.exceptions.quick_match_violations import (
        InvalidHoleScoreViolation,
    )

    e = await _escena(qm_uow, golf_course_uow, user_uow, formato=ScoringFormat.MEDAL)

    with pytest.raises(InvalidHoleScoreViolation):
        await _envia(
            qm_uow, e, e.ana, e.hueco, golpes=None, anotado=e.ocupado - timedelta(minutes=3)
        )


async def test_c9_who_scored_the_slot_is_the_one_saved_at_the_claim(
    qm_uow, golf_course_uow, user_uow
):
    """
    C9. Given Ana y Berta anotan; al ocupar, el hueco lo anotaba Berta (el reparto de ese
        momento, que calcula el caso de uso), y luego Berta tira la partida a su papelera (con
        el reparto de ahora, el hueco sería de Ana)
    When llega un golpe de la cola de Ana al hueco, de antes de ocupar
    Then 403: el reparto es el de ocupar (Berta), no el de ahora
    """
    from src.modules.quick_match.application.dto.quick_match_dto import (
        ClaimReservedSlotRequestDTO,
    )
    from src.modules.quick_match.application.use_cases.claim_reserved_slot_use_case import (
        ClaimReservedSlotUseCase,
    )
    from tests.unit.modules.quick_match.application.use_cases.test_reserved_slots_use_cases import (
        _Bloqueos,
        _Buzon,
        _Cuentas,
    )

    ana = await create_user(user_uow, f"ana_{uuid4().hex[:6]}@test.com")
    berta = await create_user(user_uow, f"berta_{uuid4().hex[:6]}@test.com")
    campo = await create_golf_course(golf_course_uow, ana.id)
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=ana.id,
        golf_course_id=campo.id,
        scoring_format=ScoringFormat.STABLEFORD,
    )
    pepe = QuickMatchParticipant.for_guest("Pepe", "López", handicap=20.0)
    hueco = QuickMatchParticipant.for_guest("Juan", "Pérez", handicap=18.4, reserved_for_link=True)
    for jugador in (QuickMatchParticipant.for_user(berta.id), pepe, hueco):
        partida.add_participant(jugador)
    berta_id = ParticipantId(berta.id.value)
    partida.start([partida.creator_participant_id, berta_id])
    ocupado = ahora_utc_sin_zona()
    partida._started_at = ocupado - timedelta(hours=2)
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    juan = UserId(uuid4())
    await ClaimReservedSlotUseCase(
        qm_uow,
        SimpleNamespace(users=_Cuentas()),
        bloqueos=_Bloqueos(),
        campos=SimpleNamespace(golf_courses=None),
        buzon=_Buzon(),
        reloj=lambda: ocupado,
    ).execute(
        ClaimReservedSlotRequestDTO(
            quick_match_id=partida.id.value,
            user_id=juan.value,
            invite_link_id=ENLACE,
            participant_id=hueco.participant_id.value,
        )
    )
    async with qm_uow:
        guardada = await qm_uow.quick_matches.find_by_id(partida.id)
        guardada._hidden_by_participant_ids = [berta_id]
        await qm_uow.quick_matches.update(guardada)
    e = SimpleNamespace(partida=guardada, ocupado=ocupado)

    hueco_de = guardada.find_participant(ParticipantId(juan.value)).claimed_slot.covered_by
    assert hueco_de == berta_id
    with pytest.raises(NotAssignedScorerViolation):
        await _envia(
            qm_uow, e, ana.id, hueco.participant_id, anotado=ocupado - timedelta(minutes=3)
        )


async def test_c10_a_score_from_while_the_previous_claimer_held_the_slot_is_not_his(
    qm_uow, golf_course_uow, user_uow
):
    """
    C10. Given Juan ocupa el hueco, Ana lo libera y luego lo ocupa Rosa
    When llega un golpe de Ana al hueco anotado mientras lo tenía Juan, y otro anotado entre
         la liberación y que lo ocupara Rosa
    Then el primero, 404 (era de Juan); el segundo entra, a nombre de Rosa
    """
    e = await _escena(qm_uow, golf_course_uow, user_uow)
    liberado = e.ocupado + timedelta(minutes=30)
    e.partida.release_slot(ParticipantId(e.juan.value), liberado)
    rosa = UserId(uuid4())
    ocupado_rosa = liberado + timedelta(minutes=20)
    e.partida.claim_slot(
        e.hueco, rosa, ENLACE, ocupado_rosa, covered_by=e.partida.creator_participant_id
    )
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)
    servidor = ocupado_rosa + timedelta(minutes=1)

    with pytest.raises(TargetParticipantNotFoundError):
        await _envia(
            qm_uow, e, e.ana, e.hueco, anotado=liberado - timedelta(minutes=5), ahora=servidor
        )
    entre = await _envia(
        qm_uow, e, e.ana, e.hueco, anotado=liberado + timedelta(minutes=5), ahora=servidor
    )

    assert entre.participant_id == rosa.value
    assert (
        e.partida.find_participant(ParticipantId(rosa.value)).claimed_slot.released_before
        == liberado
    )


# --- Revisión de seguridad y arquitectura (12 dic 2026) -----------------------------------
#
# | Caso | Situación                                                       | Resultado            |
# |------|-----------------------------------------------------------------|----------------------|
# | S1   | último hoyo al ocupar, el 3: golpe del 4 / del 5                 | entra / 404          |
# | S2   | último hoyo al liberar, el 3: golpe propio del 4 / del 5         | entra / rechazo      |
# | S3   | golpe propio anotado antes de ocupar / justo al ocupar           | rechazo / entra      |
# | S4   | el liberado vuelve a jugar: su golpe va a él, no al hueco        | su camino normal     |
# | S5   | ocupaba el hueco con la partida en su papelera: no anotaba       | rechazo al liberar   |
# | S6   | al hueco ya libre, por la vía normal, con hora anterior a        | no pisa; rellena el  |
# |      | liberarlo                                                       | vacío; después, pisa |
# | S7   | el golpe que entra por la cola deja constancia (solo ids)        | log info             |


async def _escena_con_hoyos(qm_uow, golf_course_uow, user_uow, ultimo):
    """Juan ocupa el hueco cuando el último hoyo anotado en la partida es `ultimo`."""
    from dataclasses import replace

    e = await _escena(qm_uow, golf_course_uow, user_uow)
    juan = ParticipantId(e.juan.value)
    e.partida._participants = [
        replace(p, claimed_slot=replace(p.claimed_slot, max_hole=ultimo))
        if p.participant_id == juan
        else p
        for p in e.partida._participants
    ]
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)
    return e


async def _manda_hoyo(qm_uow, e, hoyo, anotado):
    return await SubmitProxyHoleScoreUseCase(
        qm_uow, ScoringCoverageService(), reloj=lambda: e.ocupado + timedelta(minutes=1)
    ).execute(
        SubmitProxyHoleScoreRequestDTO(
            quick_match_id=e.partida.id.value,
            scorer_user_id=e.ana.value,
            target_participant_id=e.hueco.value,
            hole_number=hoyo,
            score=5,
            annotated_at=_con_zona(anotado),
        )
    )


async def test_s1_by_proxy_at_most_one_hole_after_the_last_at_the_claim(
    qm_uow, golf_course_uow, user_uow
):
    """S1. Given el último hoyo anotado al ocupar, el 3 / Then el 4 entra; el 5, 404."""
    e = await _escena_con_hoyos(qm_uow, golf_course_uow, user_uow, 3)
    antes = e.ocupado - timedelta(minutes=3)

    entra = await _manda_hoyo(qm_uow, e, 4, antes)
    with pytest.raises(TargetParticipantNotFoundError):
        await _manda_hoyo(qm_uow, e, 5, antes)

    assert entra.participant_id == e.juan.value


async def test_s2_own_at_most_one_hole_after_the_last_at_the_release(
    qm_uow, golf_course_uow, user_uow
):
    """S2. Given el último hoyo anotado al liberar, el 3 / Then su golpe del 4 entra; el 5, no."""
    from src.modules.quick_match.application.dto.quick_match_dto import (
        SubmitHoleScoreRequestDTO,
    )
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError
    from src.modules.quick_match.application.use_cases.submit_hole_score_use_case import (
        SubmitQuickMatchHoleScoreUseCase,
    )

    e = await _escena(qm_uow, golf_course_uow, user_uow)
    e.liberado = e.ocupado + timedelta(minutes=30)
    e.partida.release_slot(ParticipantId(e.juan.value), e.liberado, last_hole=3)
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)

    def _lo_suyo(hoyo):
        return SubmitQuickMatchHoleScoreUseCase(
            qm_uow, reloj=lambda: e.liberado + timedelta(minutes=1)
        ).execute(
            SubmitHoleScoreRequestDTO(
                quick_match_id=e.partida.id.value,
                player_user_id=e.juan.value,
                hole_number=hoyo,
                score=5,
                annotated_at=_con_zona(e.liberado - timedelta(minutes=3)),
            )
        )

    entra = await _lo_suyo(4)
    with pytest.raises(NotQuickMatchParticipantError):
        await _lo_suyo(5)

    assert entra.participant_id == e.hueco.value


async def test_s3_own_from_before_the_claim_is_rejected_and_from_the_claim_on_enters(
    qm_uow, golf_course_uow, user_uow
):
    """S3. Given Juan liberado / When llega lo suyo anotado antes de ocupar / Then rechazo; al ocupar, entra."""
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _liberado(qm_uow, golf_course_uow, user_uow)

    with pytest.raises(NotQuickMatchParticipantError):
        await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.ocupado - timedelta(microseconds=1))
    justo = await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.ocupado)

    assert justo.participant_id == e.hueco.value


async def test_s4_a_released_player_back_in_the_match_takes_his_normal_path(
    qm_uow, golf_course_uow, user_uow
):
    """S4. Given Juan liberado y vuelto a la partida (anota) / When anota lo suyo / Then va a él."""
    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    juan = ParticipantId(e.juan.value)
    e.partida._participants = [*e.partida._participants, QuickMatchParticipant.for_user(e.juan)]
    e.partida._scorer_ids = [*e.partida._scorer_ids, juan]
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)

    respuesta = await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.liberado - timedelta(minutes=3))

    assert respuesta.participant_id == juan.value
    assert await _golpe_de(qm_uow, e, e.hueco) is None


async def test_s5_holding_the_slot_with_the_match_in_his_trash_he_was_not_scoring(
    qm_uow, golf_course_uow, user_uow
):
    """S5. Given Juan tenía la partida en su papelera mientras ocupaba / Then no anotaba: rechazo."""
    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _escena(qm_uow, golf_course_uow, user_uow)
    juan = ParticipantId(e.juan.value)
    e.partida._hidden_by_participant_ids = [*e.partida._hidden_by_participant_ids, juan]
    e.liberado = e.ocupado + timedelta(minutes=30)
    e.partida.release_slot(juan, e.liberado)
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)

    assert e.partida.find_participant(e.hueco).released_claim.was_scorer is False
    with pytest.raises(NotQuickMatchParticipantError):
        await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.liberado - timedelta(minutes=3))


async def test_s6_to_the_freed_slot_a_score_from_before_the_release_only_fills(
    qm_uow, golf_course_uow, user_uow
):
    """
    S6. Given el hueco liberado con su golpe del hoyo 1 (de Juan)
    When Ana le manda, por la vía normal, un golpe con hora anterior a liberarlo, y otro
         posterior
    Then el primero no pisa (se queda el de Juan, 200 con él); el posterior, sí
    """
    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    await _anota_lo_suyo(qm_uow, e, e.juan, golpes=4, anotado=e.liberado - timedelta(minutes=8))
    servidor = e.liberado + timedelta(minutes=2)

    viejo = await _envia(
        qm_uow,
        e,
        e.ana,
        e.hueco,
        golpes=8,
        anotado=e.liberado - timedelta(minutes=1),
        ahora=servidor,
    )
    assert (viejo.score, (await _golpe_de(qm_uow, e, e.hueco)).score) == (4, 4)
    nuevo = await _envia(
        qm_uow,
        e,
        e.ana,
        e.hueco,
        golpes=6,
        anotado=e.liberado + timedelta(minutes=1),
        ahora=servidor,
    )

    assert (nuevo.score, (await _golpe_de(qm_uow, e, e.hueco)).score) == (6, 6)


async def test_s7_a_score_entering_through_the_queue_is_logged_with_ids(
    qm_uow, golf_course_uow, user_uow, caplog
):
    """S7. Given un golpe de la cola que entra / Then un log info con los ids (A09)."""
    import logging

    e = await _escena(qm_uow, golf_course_uow, user_uow)

    with caplog.at_level(logging.INFO):
        await _envia(qm_uow, e, e.ana, e.hueco, anotado=e.ocupado - timedelta(minutes=3))

    assert "queued score for hole 1" in caplog.text
    assert str(e.partida.id.value) in caplog.text and str(e.juan.value) in caplog.text


def test_s8_annotated_at_out_of_range_is_invalid():
    """S8. Given `annotated_at` del año 1900 o del 2200 / Then inválido (422), no un 500."""
    from datetime import datetime

    from pydantic import ValidationError

    for anno in (1900, 2200):
        with pytest.raises(ValidationError):
            SubmitProxyHoleScoreRequestDTO(
                quick_match_id=uuid4(),
                scorer_user_id=uuid4(),
                target_participant_id=uuid4(),
                hole_number=1,
                score=5,
                annotated_at=datetime(anno, 1, 1, tzinfo=UTC),
            )


async def test_l8_after_a_release_any_score_on_the_hole_is_a_409_also_his_own(
    qm_uow, golf_course_uow, user_uow
):
    """
    L8. Given Juan liberado; el hoyo 1 del hueco ya tiene un golpe suyo (de la cola, entró)
    When llega otro golpe suyo de la cola a ese hoyo
    Then 409 HOLE_ALREADY_SCORED: el hoyo ya tenía golpe, aunque fuera suyo
    """
    from src.modules.quick_match.domain.exceptions.quick_match_violations import (
        HoleAlreadyScoredViolation,
    )

    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    primero = await _anota_lo_suyo(
        qm_uow, e, e.juan, golpes=5, anotado=e.liberado - timedelta(minutes=9)
    )
    assert primero.score == 5

    with pytest.raises(HoleAlreadyScoredViolation):
        await _anota_lo_suyo(qm_uow, e, e.juan, golpes=6, anotado=e.liberado - timedelta(minutes=4))

    assert (await _golpe_de(qm_uow, e, e.hueco)).score == 5


async def test_l9_an_old_release_without_claim_time_does_not_open_the_queue(
    qm_uow, golf_course_uow, user_uow
):
    """L9. Given una liberación de antes, sin la hora de ocupar / Then su cola no entra."""
    from dataclasses import replace

    from src.modules.quick_match.application.exceptions import NotQuickMatchParticipantError

    e = await _liberado(qm_uow, golf_course_uow, user_uow)
    e.partida._participants = [
        replace(p, released_claim=replace(p.released_claim, claimed_at=None))
        if p.participant_id == e.hueco
        else p
        for p in e.partida._participants
    ]
    async with qm_uow:
        await qm_uow.quick_matches.update(e.partida)

    with pytest.raises(NotQuickMatchParticipantError):
        await _anota_lo_suyo(qm_uow, e, e.juan, anotado=e.liberado - timedelta(minutes=3))
