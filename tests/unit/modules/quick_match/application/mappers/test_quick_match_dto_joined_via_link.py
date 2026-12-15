"""
El creador sabe quién entró en su partida por el enlace de invitación (ADR-066).

| Caso | Quién pide        | Resultado                                         |
|------|-------------------|---------------------------------------------------|
| M1   | El creador        | `joined_via_link` true en quien entró por enlace  |
| M2   | Otro participante | `joined_via_link` false en todos                  |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.scoring_format import ScoringFormat
from tests.unit.modules.quick_match.conftest import por_el_enlace, sin_equipo

pytestmark = pytest.mark.asyncio


def _partida():
    creador = UserId(uuid4())
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador,
        golf_course_id=GolfCourseId(uuid4()),
        scoring_format=ScoringFormat.STABLEFORD,
    )
    por_enlace = UserId(uuid4())
    partida.add_participant(por_el_enlace(por_enlace, uuid4()))
    return partida, creador, por_enlace


def _marcas(dto) -> dict:
    return {p.user_id: p.joined_via_link for p in dto.participants}


async def test_creator_sees_who_joined_through_link(user_uow):
    """
    Given: una partida con alguien que entró por el enlace
    When: la pide su creador
    Then: ese participante sale con `joined_via_link` y el creador no
    """
    partida, creador, por_enlace = _partida()

    dto = await QuickMatchDTOMapper.to_response_dto(partida, user_uow, requester_id=creador)

    assert _marcas(dto) == {creador.value: False, por_enlace.value: True}


async def test_other_participant_does_not_see_link_mark(user_uow):
    """
    Given: la misma partida
    When: la pide quien entró por el enlace
    Then: nadie sale marcado: es cosa del creador
    """
    partida, _creador, por_enlace = _partida()

    dto = await QuickMatchDTOMapper.to_response_dto(partida, user_uow, requester_id=por_enlace)

    assert not any(_marcas(dto).values())


async def test_participant_without_team_shows_team_pending(user_uow):
    """
    Given: un Fourball con alguien que entró por el enlace, sin equipo (ADR-066)
    When: se convierte la partida
    Then: ese sale con `team_pending` y el creador (en el A) no
    """
    from src.shared.domain.value_objects.match_format import MatchFormat

    creador = UserId(uuid4())
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador,
        golf_course_id=GolfCourseId(uuid4()),
        match_format=MatchFormat.FOURBALL,
    )
    juan = UserId(uuid4())
    sin_equipo(partida, QuickMatchParticipant.for_user(juan))

    dto = await QuickMatchDTOMapper.to_response_dto(partida, user_uow, requester_id=creador)

    assert {p.user_id: p.team_pending for p in dto.participants} == {
        creador.value: False,
        juan.value: True,
    }
