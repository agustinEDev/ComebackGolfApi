"""
La barra de quien ocupa un hueco con su enlace personal (ADR-067): la que le puso el creador,
fija (15 dic 2026); si el creador le libera, el hueco vuelve con ella.

| Caso | Situación                                         | Resultado                              |
|------|---------------------------------------------------|----------------------------------------|
| B1   | Ocupa el hueco                                    | Juega con la del hueco; el hueco la    |
|      |                                                   | recuerda                               |
| B3   | El creador le libera                              | Vuelve el invitado con la barra que le |
|      |                                                   | puso el creador                        |
| B4   | Liberar un hueco ocupado antes (sin barra guardada)| Se queda la que tenía quien lo ocupó  |
| B5   | Ocupa en juego                                    | Con la del hueco y el índice fijado    |
"""

from uuid import uuid4

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.scoring_format import ScoringFormat

ENLACE = uuid4()
BLANCA = (TeeColor.WHITE, Gender.MALE)
ROJA = (TeeColor.RED, Gender.FEMALE)


def _partida() -> tuple[QuickMatch, QuickMatchParticipant]:
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=UserId(uuid4()),
        golf_course_id=GolfCourseId(uuid4()),
        scoring_format=ScoringFormat.STABLEFORD,
    )
    hueco = QuickMatchParticipant.for_guest(
        "Juan",
        "Pérez",
        handicap=18.4,
        tee_color=TeeColor.WHITE,
        tee_gender=Gender.MALE,
        reserved_for_link=True,
    )
    partida.add_participant(hueco)
    return partida, hueco


def _barra(p: QuickMatchParticipant) -> tuple:
    return (p.tee_color, p.tee_gender)


def test_claim_slot_plays_with_its_tee_and_remembers_it():
    """
    B1. Given un hueco con la barra blanca que le puso el creador
    When: Juan lo ocupa
    Then: juega con la blanca, y el hueco la recuerda
    """
    partida, hueco = _partida()
    juan = UserId(uuid4())

    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    suyo = partida.find_participant(ParticipantId(juan.value))
    assert _barra(suyo) == BLANCA
    assert (suyo.claimed_slot.tee_color, suyo.claimed_slot.tee_gender) == BLANCA


def test_release_slot_gives_back_the_creator_tee():
    """
    B3. Given Juan en el hueco de la barra blanca
    When: el creador le libera
    Then: vuelve el invitado con la blanca
    """
    partida, hueco = _partida()
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    partida.release_slot(ParticipantId(juan.value), ahora_utc_sin_zona())

    assert _barra(partida.find_participant(hueco.participant_id)) == BLANCA


def test_release_old_claim_without_saved_tee_keeps_the_current_one():
    """
    B4. Given un hueco ocupado antes de ADR-067 (sin su barra guardada), con la roja
    When: se libera
    Then: se queda la roja que tenía
    """
    from dataclasses import replace

    partida, hueco = _partida()
    juan = UserId(uuid4())
    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())
    suyo = partida.find_participant(ParticipantId(juan.value))
    viejo = replace(
        suyo,
        tee_color=ROJA[0],
        tee_gender=ROJA[1],
        claimed_slot=replace(suyo.claimed_slot, tee_color=None, tee_gender=None),
    )

    vuelve = viejo.released()

    assert _barra(vuelve) == ROJA


def test_claim_slot_in_play_keeps_its_tee_and_frozen_index():
    """
    B5. Given la partida en juego, con el índice del hueco fijado
    When: Juan ocupa el hueco
    Then: juega con la barra del hueco y el índice fijado
    """
    partida, hueco = _partida()
    partida.start([partida.creator_participant_id])
    partida.freeze_handicaps({})
    juan = UserId(uuid4())

    partida.claim_slot(hueco.participant_id, juan, ENLACE, ahora_utc_sin_zona())

    suyo = partida.find_participant(ParticipantId(juan.value))
    assert _barra(suyo) == BLANCA
    assert suyo.handicap_frozen and suyo.starting_handicap == 18.4
