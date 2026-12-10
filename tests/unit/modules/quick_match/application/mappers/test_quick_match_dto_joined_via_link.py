"""
El creador ve quién espera a que le ponga equipo en una partida por parejas (ADR-066).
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

pytestmark = pytest.mark.asyncio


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
    partida.add_participant_without_team(QuickMatchParticipant.for_user(juan))

    dto = await QuickMatchDTOMapper.to_response_dto(partida, user_uow, requester_id=creador)

    assert {p.user_id: p.team_pending for p in dto.participants} == {
        creador.value: False,
        juan.value: True,
    }
