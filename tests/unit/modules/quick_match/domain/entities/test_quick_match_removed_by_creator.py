"""
Quien quitó el creador no vuelve por el enlace (Agustín, 10 dic 2026): la partida lo
recuerda hasta que el creador le vuelva a añadir.

| Caso | Situación                                        | Resultado                   |
|------|--------------------------------------------------|-----------------------------|
| Q1   | El creador quita a Juan                          | Fuera y recordado           |
| Q2   | Juan se va él solo                               | Fuera, sin recordar         |
| Q3   | El creador le vuelve a añadir                    | Dentro y ya no recordado    |
"""

from uuid import uuid4

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.scoring_format import ScoringFormat


def _partida_con_juan():
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=UserId(uuid4()),
        golf_course_id=GolfCourseId(uuid4()),
        scoring_format=ScoringFormat.STABLEFORD,
    )
    juan = QuickMatchParticipant.for_user(UserId(uuid4()))
    partida.add_participant(juan)
    return partida, juan


def test_removed_by_creator_is_remembered():
    """Given: Juan en la partida When: el creador le quita Then: fuera y recordado"""
    partida, juan = _partida_con_juan()

    partida.remove_participant(juan.participant_id, by_creator=True)

    assert not partida.is_participant(juan.participant_id)
    assert partida.was_removed_by_creator(juan.participant_id)


def test_leaving_alone_is_not_remembered():
    """Given: Juan en la partida When: se va él solo Then: fuera, sin recordar"""
    partida, juan = _partida_con_juan()

    partida.remove_participant(juan.participant_id)

    assert not partida.was_removed_by_creator(juan.participant_id)


def test_creator_adding_again_clears_the_mark():
    """Given: Juan quitado por el creador When: el creador le añade otra vez Then: sin marca"""
    partida, juan = _partida_con_juan()
    partida.remove_participant(juan.participant_id, by_creator=True)

    partida.add_participant(juan)

    assert partida.is_participant(juan.participant_id)
    assert not partida.was_removed_by_creator(juan.participant_id)
