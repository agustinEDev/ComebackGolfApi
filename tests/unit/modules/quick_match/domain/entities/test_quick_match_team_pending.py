"""
Entrar por el enlace en una partida por parejas sin equipo (ADR-066, Agustín 10 dic 2026):
lo asigna quien invita, y no se empieza hasta que todos lo tengan.

| Caso | Situación                                            | Resultado                           |
|------|------------------------------------------------------|-------------------------------------|
| T1   | Fourball: entra sin equipo                           | Dentro, pendiente de equipo         |
| T2   | Sin equipos (libre o individual): «sin equipo»       | InvalidTeamAssignmentViolation      |
| T3   | Sin equipo con la partida llena                      | QuickMatchFullViolation             |
| T4   | El creador le asigna el B                            | Con equipo; ya no está pendiente    |
| T5   | Asignar a un equipo lleno                            | QuickMatchFullViolation             |
| T6   | Asignar con la partida empezada / sin formato        | Violación de estado / de equipo     |
| T7   | Empezar con alguien sin equipo                       | ParticipantsWithoutTeamViolation,   |
|      |                                                      | `PARTICIPANTS_WITHOUT_TEAM`         |
| T8   | Cambiar de equipo a quien ya lo tiene                | Se mueve, si cabe                   |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    InvalidQuickMatchStatusViolation,
    InvalidTeamAssignmentViolation,
    ParticipantsWithoutTeamViolation,
    QuickMatchFullViolation,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.scoring_format import ScoringFormat


def _partida(**formato) -> QuickMatch:
    return QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=UserId(uuid4()),
        golf_course_id=GolfCourseId(uuid4()),
        **(formato or {"match_format": MatchFormat.FOURBALL}),
    )


def _jugador() -> QuickMatchParticipant:
    return QuickMatchParticipant.for_user(UserId(uuid4()))


def test_add_without_team_in_fourball_leaves_participant_pending():
    """
    Given: un Fourball con el creador en el A
    When: entra alguien sin equipo
    Then: está dentro y pendiente de equipo; el creador no
    """
    partida = _partida()
    juan = _jugador()

    partida.add_participant_without_team(juan)

    assert partida.is_participant(juan.participant_id)
    assert partida.participants_without_team() == [juan.participant_id]


@pytest.mark.parametrize(
    "formato",
    [{"match_format": MatchFormat.SINGLES}, {"scoring_format": ScoringFormat.STABLEFORD}],
)
def test_add_without_team_in_format_without_teams_is_rejected(formato):
    """
    Given: una partida sin equipos (individual o libre)
    When: se intenta meter a alguien «sin equipo»
    Then: InvalidTeamAssignmentViolation: ahí no hay equipo que poner
    """
    with pytest.raises(InvalidTeamAssignmentViolation):
        _partida(**formato).add_participant_without_team(_jugador())


def test_add_without_team_when_full_is_rejected():
    """
    Given: un Fourball con 4 jugadores
    When: entra un quinto sin equipo
    Then: QuickMatchFullViolation
    """
    partida = _partida()
    for _ in range(3):
        partida.add_participant_without_team(_jugador())

    with pytest.raises(QuickMatchFullViolation):
        partida.add_participant_without_team(_jugador())


def test_assign_team_to_pending_participant():
    """
    Given: alguien pendiente de equipo en un Fourball
    When: el creador le pone en el B
    Then: está en el B y ya no queda nadie pendiente
    """
    partida = _partida()
    juan = _jugador()
    partida.add_participant_without_team(juan)

    partida.assign_team(juan.participant_id, "B")

    assert partida.find_participant(juan.participant_id).team == "B"
    assert partida.participants_without_team() == []


def test_assign_team_to_full_team_is_rejected():
    """
    Given: un Fourball con el A completo
    When: se pone en el A a un pendiente
    Then: QuickMatchFullViolation y sigue pendiente
    """
    partida = _partida()
    partida.add_participant(QuickMatchParticipant.for_user(UserId(uuid4()), team="A"))
    juan = _jugador()
    partida.add_participant_without_team(juan)

    with pytest.raises(QuickMatchFullViolation):
        partida.assign_team(juan.participant_id, "A")

    assert partida.participants_without_team() == [juan.participant_id]


def test_assign_team_to_someone_already_in_team_moves_them_if_room():
    """
    Given: un Fourball con el creador y otro en el A
    When: se pasa ese otro al B
    Then: queda en el B (moverse dentro de su propio equipo también vale)
    """
    partida = _partida()
    otro = QuickMatchParticipant.for_user(UserId(uuid4()), team="A")
    partida.add_participant(otro)

    partida.assign_team(otro.participant_id, "A")
    partida.assign_team(otro.participant_id, "B")

    assert partida.find_participant(otro.participant_id).team == "B"


def test_assign_team_when_started_or_without_teams_is_rejected():
    """
    Given: un individual, y un Fourball ya empezado
    When: se asigna un equipo
    Then: InvalidTeamAssignmentViolation y InvalidQuickMatchStatusViolation
    """
    individual = _partida(match_format=MatchFormat.SINGLES)
    with pytest.raises(InvalidTeamAssignmentViolation):
        individual.assign_team(individual.creator_participant_id, "A")

    fourball = _partida()
    for equipo in ("A", "B", "B"):
        fourball.add_participant(QuickMatchParticipant.for_user(UserId(uuid4()), team=equipo))
    fourball.start([fourball.creator_participant_id])
    with pytest.raises(InvalidQuickMatchStatusViolation):
        fourball.assign_team(fourball.creator_participant_id, "B")


def test_assign_team_with_bad_team_or_unknown_participant_is_rejected():
    """
    Given: un Fourball
    When: se asigna el equipo «C», o a quien no está
    Then: InvalidTeamAssignmentViolation y NotQuickMatchParticipantViolation
    """
    from src.modules.quick_match.domain.exceptions.quick_match_violations import (
        NotQuickMatchParticipantViolation,
    )

    partida = _partida()
    with pytest.raises(InvalidTeamAssignmentViolation):
        partida.assign_team(partida.creator_participant_id, "C")
    with pytest.raises(NotQuickMatchParticipantViolation):
        partida.assign_team(ParticipantId(uuid4()), "B")


def test_start_with_participant_without_team_is_rejected_with_code():
    """
    Given: un Fourball completo con uno pendiente de equipo
    When: se intenta empezar
    Then: ParticipantsWithoutTeamViolation con `PARTICIPANTS_WITHOUT_TEAM`, sigue PENDING
    """
    partida = _partida()
    partida.add_participant(QuickMatchParticipant.for_user(UserId(uuid4()), team="A"))
    partida.add_participant(QuickMatchParticipant.for_user(UserId(uuid4()), team="B"))
    partida.add_participant_without_team(_jugador())

    with pytest.raises(ParticipantsWithoutTeamViolation) as error:
        partida.start([partida.creator_participant_id])

    assert error.value.error_code == "PARTICIPANTS_WITHOUT_TEAM"
    assert partida.status.is_pending()
