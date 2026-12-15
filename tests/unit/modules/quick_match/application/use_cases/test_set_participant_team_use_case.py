"""
El creador pone el equipo a quien entró sin él por el enlace (ADR-066).

| Caso | Situación                                  | Resultado                         |
|------|--------------------------------------------|-----------------------------------|
| S1   | El creador le pone el B                    | En el B; ya no está pendiente     |
| S2   | Otro participante lo intenta               | NotQuickMatchCreatorError         |
| S3   | La partida no existe                       | QuickMatchNotFoundError           |
"""

from uuid import uuid4

import pytest

from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.quick_match.application.dto.quick_match_dto import (
    SetParticipantTeamRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.use_cases.set_participant_team_use_case import (
    SetParticipantTeamUseCase,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.match_format import MatchFormat
from tests.unit.modules.quick_match.conftest import sin_equipo

pytestmark = pytest.mark.asyncio


async def _escena(qm_uow):
    creador, juan = UserId(uuid4()), UserId(uuid4())
    partida = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creador,
        golf_course_id=GolfCourseId(uuid4()),
        match_format=MatchFormat.FOURBALL,
    )
    sin_equipo(partida, QuickMatchParticipant.for_user(juan))
    async with qm_uow:
        await qm_uow.quick_matches.add(partida)
    return partida, creador, juan


def _pide(partida_id, quien, juan, team="B"):
    return SetParticipantTeamRequestDTO(
        quick_match_id=partida_id,
        requester_id=quien.value,
        target_participant_id=juan.value,
        team=team,
    )


async def test_creator_assigns_team_to_pending_participant(qm_uow, user_uow):
    """
    Given: Juan entró sin equipo en el Fourball del creador
    When: el creador le pone el B
    Then: la respuesta le muestra en el B y sin pendiente
    """
    partida, creador, juan = await _escena(qm_uow)

    dto = await SetParticipantTeamUseCase(qm_uow, user_uow).execute(
        _pide(partida.id.value, creador, juan)
    )

    suyo = next(p for p in dto.participants if p.user_id == juan.value)
    assert suyo.team == "B" and suyo.team_pending is False


async def test_other_participant_cannot_assign_team(qm_uow, user_uow):
    """
    Given: la misma partida
    When: Juan intenta ponerse equipo él mismo
    Then: NotQuickMatchCreatorError
    """
    partida, _creador, juan = await _escena(qm_uow)

    with pytest.raises(NotQuickMatchCreatorError):
        await SetParticipantTeamUseCase(qm_uow, user_uow).execute(
            _pide(partida.id.value, juan, juan)
        )


async def test_assign_team_in_missing_match_raises_not_found(qm_uow, user_uow):
    """
    Given: una partida que no existe
    When: se asigna un equipo
    Then: QuickMatchNotFoundError
    """
    juan = UserId(uuid4())

    with pytest.raises(QuickMatchNotFoundError):
        await SetParticipantTeamUseCase(qm_uow, user_uow).execute(_pide(uuid4(), juan, juan))
