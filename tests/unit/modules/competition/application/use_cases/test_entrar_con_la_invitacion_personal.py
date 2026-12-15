"""
Entrar en un torneo con el enlace personal de una invitación (ADR-067).

| Caso | Situación                                         | Resultado                               |
|------|---------------------------------------------------|-----------------------------------------|
| C1   | Juan entra                                        | Se ata a él y la acepta: inscrito       |
| C2   | Juan otra vez                                     | `already_in`                            |
| C3   | Bea, después                                      | TAKEN                                   |
| C4   | De otro torneo, con correo, o que no existe       | CLOSED                                  |
| C5   | Juan sin género                                   | GenderRequiredError; queda atada a él y |
|      |                                                   | pendiente; Bea, TAKEN; con género, entra|
| C6   | Anulada por el organizador                        | CLOSED                                  |
| C7   | Torneo lleno                                      | FULL                                    |
"""

from uuid import uuid4

import pytest

from src.modules.competition.application.dto.invitation_dto import (
    ClaimPersonalInvitationRequestDTO,
    SendInvitationByEmailRequestDTO,
    SendPersonalInvitationRequestDTO,
)
from src.modules.competition.application.exceptions import InvitacionPersonalNoDisponibleError
from src.modules.competition.application.services.genero_obligatorio import GenderRequiredError
from src.modules.competition.application.use_cases.claim_personal_invitation_use_case import (
    ClaimPersonalInvitationUseCase,
)
from src.modules.competition.application.use_cases.respond_to_invitation_use_case import (
    RespondToInvitationUseCase,
)
from src.modules.competition.application.use_cases.send_invitation_by_email_use_case import (
    SendInvitationByEmailUseCase,
)
from src.modules.competition.application.use_cases.send_personal_invitation_use_case import (
    SendPersonalInvitationUseCase,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as CompetitionInMemoryUoW,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as UserInMemoryUoW,
)
from src.shared.domain.value_objects.gender import Gender
from tests.unit.modules.competition.application.use_cases.test_respond_to_invitation_use_case import (
    TestRespondToInvitationUseCase as _Ayudas,
)

pytestmark = pytest.mark.asyncio

_ayudas = _Ayudas()


@pytest.fixture
def uows():
    return CompetitionInMemoryUoW(), UserInMemoryUoW()


async def _escena(uows, plazas=24):
    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email=f"ana{uuid4().hex[:6]}@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id, max_players=plazas)
    invitacion = await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(
        SendPersonalInvitationRequestDTO(
            competition_id=torneo.id, inviter_id=ana.id.value, invitee_name="Juan Pérez"
        )
    )
    return ana, torneo, invitacion


def _entrar(uows, torneo, invitacion_id, quien):
    comp_uow, user_uow = uows
    return ClaimPersonalInvitationUseCase(
        comp_uow, RespondToInvitationUseCase(comp_uow, user_uow)
    ).execute(
        ClaimPersonalInvitationRequestDTO(
            competition_id=torneo.id, invitation_id=invitacion_id, user_id=quien.id.value
        )
    )


async def _leer(uows, invitacion_id):
    comp_uow, _ = uows
    async with comp_uow:
        return await comp_uow.invitations.find_by_id(InvitationId(invitacion_id))


async def _inscrito(uows, torneo, quien):
    comp_uow, _ = uows
    async with comp_uow:
        inscripcion = await comp_uow.enrollments.find_by_user_and_competition(
            quien.id, CompetitionId(torneo.id)
        )
    return inscripcion is not None and inscripcion.is_approved()


async def test_juan_enters_and_then_again_and_bea_finds_it_taken(uows):
    """C1, C2, C3"""
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan@test.com")
    bea = await _ayudas._create_user(uows[1], email="bea@test.com")

    primera = await _entrar(uows, torneo, invitacion.id, juan)
    segunda = await _entrar(uows, torneo, invitacion.id, juan)
    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, bea)

    assert (primera.already_in, primera.invitee_name) == (False, "Juan Pérez")
    assert segunda.already_in is True
    assert error.value.motivo == "TAKEN"
    guardada = await _leer(uows, invitacion.id)
    assert guardada.status is InvitationStatus.ACCEPTED and guardada.is_for_user(juan.id)
    assert await _inscrito(uows, torneo, juan)
    assert not await _inscrito(uows, torneo, bea)


async def test_another_tournament_an_email_one_or_unknown_is_closed(uows):
    """C4"""
    comp_uow, user_uow = uows
    ana, torneo, invitacion = await _escena(uows)
    _, otro_torneo, _ = await _escena(uows)
    juan = await _ayudas._create_user(user_uow, email="juan4@test.com")
    por_correo = await SendInvitationByEmailUseCase(comp_uow, user_uow).execute(
        SendInvitationByEmailRequestDTO(
            competition_id=torneo.id, inviter_id=ana.id.value, invitee_email="x@test.com"
        )
    )

    for torneo_id, invitacion_id in (
        (otro_torneo, invitacion.id),
        (torneo, por_correo.id),
        (torneo, uuid4()),
    ):
        with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
            await _entrar(uows, torneo_id, invitacion_id, juan)
        assert error.value.motivo == "CLOSED"


async def test_without_gender_it_stays_his_and_pending_until_he_has_it(uows):
    """C5"""
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan5@test.com", gender=None)
    bea = await _ayudas._create_user(uows[1], email="bea5@test.com")

    with pytest.raises(GenderRequiredError):
        await _entrar(uows, torneo, invitacion.id, juan)
    guardada = await _leer(uows, invitacion.id)
    assert guardada.is_pending() and guardada.is_for_user(juan.id)
    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, bea)
    assert error.value.motivo == "TAKEN"

    juan.update_profile(gender=Gender.MALE)
    async with uows[1]:
        await uows[1].users.save(juan)
    respuesta = await _entrar(uows, torneo, invitacion.id, juan)

    assert respuesta.already_in is False
    assert await _inscrito(uows, torneo, juan)


async def test_a_cancelled_one_is_closed(uows):
    """C6"""
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan6@test.com")
    comp_uow, _ = uows
    async with comp_uow:
        guardada = await comp_uow.invitations.find_by_id(InvitationId(invitacion.id))
        guardada.cancel()
        await comp_uow.invitations.update(guardada)

    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, juan)

    assert error.value.motivo == "CLOSED"


async def test_a_full_tournament_is_full(uows):
    """C7"""
    ana, torneo, invitacion = await _escena(uows, plazas=2)
    comp_uow, user_uow = uows
    otra = await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(
        SendPersonalInvitationRequestDTO(
            competition_id=torneo.id, inviter_id=ana.id.value, invitee_name="Luis"
        )
    )
    juan = await _ayudas._create_user(user_uow, email="juan7@test.com")
    luis = await _ayudas._create_user(user_uow, email="luis7@test.com")
    await _entrar(uows, torneo, otra.id, luis)

    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, juan)

    assert error.value.motivo == "FULL"
