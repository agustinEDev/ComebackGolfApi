"""
Lo que enseña de un torneo el enlace de invitación (ADR-066): lo justo, también de una
privada, para quien tiene el enlace.

| Caso | Situación                         | Resultado                                         |
|------|-----------------------------------|---------------------------------------------------|
| F1   | Abierto con sitio                 | OPEN, plazas libres, creador, nombre, fecha, tipo |
| F2   | Lleno                             | FULL, 0 plazas                                    |
| F3   | Inscripciones cerradas            | CLOSED                                            |
| F4   | No existe                         | CompetitionNotFoundError                          |
"""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.competition_dto import CreateCompetitionRequestDTO
from src.modules.competition.application.dto.invite_link_entry_dto import (
    GetCompetitionInviteCardRequestDTO,
)
from src.modules.competition.application.exceptions import CompetitionNotFoundError
from src.modules.competition.application.use_cases.create_competition_use_case import (
    CreateCompetitionUseCase,
)
from src.modules.competition.application.use_cases.get_competition_invite_card_use_case import (
    GetCompetitionInviteCardUseCase,
)
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.services.location_builder import LocationBuilder
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.visibility import Visibility
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.gender import Gender

pytestmark = pytest.mark.asyncio


def _pide(competition_id):
    return GetCompetitionInviteCardRequestDTO(competition_id=competition_id)


class _Usuarios:
    async def find_by_id(self, user_id):
        return SimpleNamespace(id=user_id, gender=Gender.MALE, handicap=None, email=None)

    async def lock_active(self, _user_id):
        return True


async def _torneo(uow, creador, max_players=24) -> CompetitionId:
    creado = await CreateCompetitionUseCase(
        uow, LocationBuilder(uow.countries), _Usuarios()
    ).execute(
        CreateCompetitionRequestDTO(
            name="Copa de Invierno",
            start_date=date(2030, 12, 20),
            end_date=date(2030, 12, 21),
            main_country="ES",
            play_mode="HANDICAP",
            max_players=max_players,
        ),
        creador,
    )
    return CompetitionId(creado.id)


async def _aprobadas(uow, torneo) -> int:
    async with uow:
        return await uow.enrollments.count_approved_by_competition(torneo)


async def test_card_open_tournament_shows_free_places_and_data():
    """
    Given: un torneo abierto de 24 plazas
    When: se pide su ficha para el enlace
    Then: OPEN, sus plazas libres, su creador, nombre, primer día y tipo
    """
    uow = InMemoryUnitOfWork()
    creador = UserId(uuid4())
    torneo = await _torneo(uow, creador)

    ficha = await GetCompetitionInviteCardUseCase(uow, usuarios=_Usuarios()).execute(
        _pide(torneo.value)
    )

    assert ficha.state == "OPEN"
    assert ficha.free_places == 24 - await _aprobadas(uow, torneo)
    assert ficha.creator_id == creador.value
    assert ficha.name == "Copa de Invierno"
    assert ficha.start_date == date(2030, 12, 20)
    assert ficha.tournament_type == "RYDER_CUP"


async def test_card_full_tournament_is_full():
    """
    Given: un torneo con todas sus plazas aprobadas
    When: se pide su ficha
    Then: FULL y 0 plazas libres
    """
    uow = InMemoryUnitOfWork()
    torneo = await _torneo(uow, UserId(uuid4()), max_players=2)
    async with uow:
        for _ in range(2 - await uow.enrollments.count_approved_by_competition(torneo)):
            await uow.enrollments.add(
                Enrollment.direct_enroll(
                    id=EnrollmentId.generate(), competition_id=torneo, user_id=UserId(uuid4())
                )
            )

    ficha = await GetCompetitionInviteCardUseCase(uow, usuarios=_Usuarios()).execute(
        _pide(torneo.value)
    )

    assert ficha.state == "FULL"
    assert ficha.free_places == 0


async def test_card_closed_tournament_is_closed():
    """
    Given: un torneo con las inscripciones cerradas
    When: se pide su ficha
    Then: CLOSED
    """
    uow = InMemoryUnitOfWork()
    torneo = await _torneo(uow, UserId(uuid4()))
    async with uow:
        competicion = await uow.competitions.find_by_id(torneo)
        competicion.close_enrollments()
        await uow.competitions.update(competicion)

    ficha = await GetCompetitionInviteCardUseCase(uow, usuarios=_Usuarios()).execute(
        _pide(torneo.value)
    )

    assert ficha.state == "CLOSED"


async def test_card_missing_tournament_raises_not_found():
    """
    Given: un torneo que no existe
    When: se pide su ficha
    Then: CompetitionNotFoundError
    """
    with pytest.raises(CompetitionNotFoundError):
        await GetCompetitionInviteCardUseCase(InMemoryUnitOfWork(), usuarios=_Usuarios()).execute(
            _pide(uuid4())
        )


async def test_card_with_teams_formed_is_closed():
    """
    Given: un torneo abierto con los equipos ya formados
    When: se pide su ficha
    Then: CLOSED: el enlace no deja entrar (ADR-066)
    """
    from src.modules.competition.domain.entities.team_assignment import TeamAssignment
    from src.modules.competition.domain.value_objects.team_assignment_mode import (
        TeamAssignmentMode,
    )

    uow = InMemoryUnitOfWork()
    creador = UserId(uuid4())
    torneo = await _torneo(uow, creador)
    async with uow:
        await uow.team_assignments.add(
            TeamAssignment.create(
                competition_id=torneo,
                team_a_player_ids=[creador],
                team_b_player_ids=[UserId(uuid4())],
                mode=TeamAssignmentMode.MANUAL,
            )
        )

    ficha = await GetCompetitionInviteCardUseCase(uow, usuarios=_Usuarios()).execute(
        _pide(torneo.value)
    )

    assert ficha.state == "CLOSED"


async def test_card_says_if_the_tournament_is_private():
    """
    Given: un torneo privado (por defecto) que luego pasa a público
    When: se pide su ficha antes y después
    Then: privado y luego no: aprobar cada entrada solo vale en un privado (ADR-066)
    """
    uow = InMemoryUnitOfWork()
    torneo = await _torneo(uow, UserId(uuid4()))
    antes = await GetCompetitionInviteCardUseCase(uow, usuarios=_Usuarios()).execute(
        _pide(torneo.value)
    )
    async with uow:
        competicion = await uow.competitions.find_by_id(torneo)
        competicion._visibility = Visibility.PUBLIC
        await uow.competitions.update(competicion)

    despues = await GetCompetitionInviteCardUseCase(uow, usuarios=_Usuarios()).execute(
        _pide(torneo.value)
    )

    assert (antes.is_private, despues.is_private) == (True, False)


async def test_card_says_if_the_viewer_is_already_invited():
    """
    Given: un torneo; Eva con una invitación a su correo verificado, Bea con una inscripción
           INVITED, Juan sin nada
    When: cada uno pide la ficha con su sesión; y un visitante sin ella
    Then: Eva y Bea ya invitadas; Juan y el visitante, no (ADR-066)
    """
    uow = InMemoryUnitOfWork()
    creador = UserId(uuid4())
    torneo = await _torneo(uow, creador)
    eva, bea, juan = UserId(uuid4()), UserId(uuid4()), UserId(uuid4())
    async with uow:
        await uow.invitations.add(
            Invitation.create(
                id=InvitationId.generate(),
                competition_id=torneo,
                inviter_id=creador,
                invitee_email="eva@test.com",
            )
        )
        await uow.enrollments.add(
            Enrollment.invite(id=EnrollmentId.generate(), competition_id=torneo, user_id=bea)
        )

    class _Correos:
        async def find_by_id(self, user_id):
            correo = "eva@test.com" if user_id == eva else None
            return SimpleNamespace(
                id=user_id,
                email=SimpleNamespace(value=correo) if correo else None,
                email_verified=correo is not None,
            )

    caso = GetCompetitionInviteCardUseCase(uow, usuarios=_Correos())
    vistas = [
        await caso.execute(
            GetCompetitionInviteCardRequestDTO(
                competition_id=torneo.value, viewer_id=q.value if q else None
            )
        )
        for q in (eva, bea, juan, None)
    ]

    assert [v.viewer_invited for v in vistas] == [True, True, False, False]
