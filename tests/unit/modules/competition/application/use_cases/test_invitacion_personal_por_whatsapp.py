"""
Invitar por WhatsApp a un torneo (ADR-067): una invitación personal, solo con el nombre.

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| W1   | El organizador invita a «Juan» por WhatsApp        | Pendiente, personal, sin correo ni     |
|      |                                                    | cuenta; el organizador ve el nombre    |
| W2   | Dos con el mismo nombre                            | Dos invitaciones (cada una, un sitio)  |
| W3   | No manda correo ni gasta del cupo de correos       | Sin correo; el cupo, intacto           |
| W4   | Otro usuario                                       | NotCompetitionCreatorError             |
| W5   | Los invitados de una personal y una por correo     | Sin error: la personal no lleva correo |
| W6   | La ficha del enlace: una personal caducada         | No cuenta como sitio                   |
| W7   | Al reabrir, una personal que vuelve                | No se le manda correo (no lo tiene);   |
|      |                                                    | a la de correo, sí                     |
"""

import pytest

from src.modules.competition.application.dto.invitation_dto import (
    SendPersonalInvitationRequestDTO,
)
from src.modules.competition.application.exceptions import NotCompetitionCreatorError
from src.modules.competition.application.use_cases.send_personal_invitation_use_case import (
    SendPersonalInvitationUseCase,
)
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from tests.unit.modules.competition.application.use_cases.test_send_invitation_by_email_use_case import (
    TestSendInvitationByEmailUseCase as _Ayudas,
)

pytestmark = pytest.mark.asyncio

_ayudas = _Ayudas()


class _Correos:
    def __init__(self):
        self.enviados: list = []

    async def send_invitation_email(self, **datos):
        self.enviados.append(datos)
        return True


class _Cupo:
    def __init__(self):
        self.reservas = 0

    def reserva(self, inviter_id):
        self.reservas += 1
        return object()

    def devuelve(self, reserva):
        self.reservas -= 1


def _pide(torneo, quien, nombre="Juan Pérez"):
    return SendPersonalInvitationRequestDTO(
        competition_id=torneo.id, inviter_id=quien.id.value, invitee_name=nombre
    )


@pytest.fixture
def uows():
    from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
        InMemoryUnitOfWork,
    )
    from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
        InMemoryUnitOfWork as UserInMemoryUoW,
    )

    return InMemoryUnitOfWork(), UserInMemoryUoW()


async def test_the_organiser_invites_someone_by_name(uows):
    """W1, W3"""
    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)
    correos, cupo = _Correos(), _Cupo()

    respuesta = await SendPersonalInvitationUseCase(
        comp_uow, user_uow, email_service=correos, cupo=cupo
    ).execute(_pide(torneo, ana))

    assert respuesta.status == "PENDING"
    assert (respuesta.invitee_email, respuesta.invitee_user_id) == (None, None)
    assert respuesta.invitee_name == "Juan Pérez"
    async with comp_uow:
        guardada = await comp_uow.invitations.find_by_id(InvitationId(respuesta.id))
    assert guardada.is_personal and guardada.invitee_name == "Juan Pérez"
    assert correos.enviados == [] and cupo.reservas == 0


async def test_two_with_the_same_name_are_two_invitations(uows):
    """W2"""
    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana2@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)
    caso = SendPersonalInvitationUseCase(comp_uow, user_uow)

    una = await caso.execute(_pide(torneo, ana))
    otra = await caso.execute(_pide(torneo, ana))

    assert una.id != otra.id


async def test_someone_else_cannot_invite(uows):
    """W4"""
    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana3@test.com")
    bea = await _ayudas._create_user(user_uow, email="bea3@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)

    with pytest.raises(NotCompetitionCreatorError):
        await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(_pide(torneo, bea))


async def test_a_personal_and_an_email_invitation_count_their_invitees(uows):
    """W5"""
    from datetime import datetime
    from uuid import uuid4

    from src.modules.competition.application.services.numero_de_los_invitados import (
        invitados_de,
    )
    from src.modules.competition.domain.entities.invitation import Invitation
    from src.modules.competition.domain.value_objects.competition_id import CompetitionId
    from src.modules.competition.domain.value_objects.invitation_status import (
        InvitationStatus,
    )
    from src.modules.user.domain.value_objects.user_id import UserId

    _, user_uow = uows
    juan = await _ayudas._create_user(user_uow, email="juan5@test.com")

    def una(**quien):
        return Invitation.reconstruct(
            id=InvitationId.generate(),
            competition_id=CompetitionId(uuid4()),
            inviter_id=UserId(uuid4()),
            status=InvitationStatus.PENDING,
            expires_at=datetime(2099, 1, 1),
            **quien,
        )

    async with user_uow:
        invitados = await invitados_de(
            [una(invitee_email=None, invitee_name="Luis"), una(invitee_email="juan5@test.com")],
            user_uow.users,
        )

    assert invitados == {juan.id}


async def test_an_expired_personal_invitation_is_not_a_place(uows):
    """W6"""
    from datetime import timedelta

    from src.modules.competition.application.dto.invite_link_entry_dto import (
        GetCompetitionInviteCardRequestDTO,
    )
    from src.modules.competition.application.use_cases.get_competition_invite_card_use_case import (
        GetCompetitionInviteCardUseCase,
    )

    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana6@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)
    caso = SendPersonalInvitationUseCase(comp_uow, user_uow)
    viva = await caso.execute(_pide(torneo, ana))
    caducada = await caso.execute(_pide(torneo, ana))
    async with comp_uow:
        vieja = await comp_uow.invitations.find_by_id(InvitationId(caducada.id))
        vieja._expires_at = vieja.created_at - timedelta(minutes=1)
        await comp_uow.invitations.update(vieja)

    ficha = await GetCompetitionInviteCardUseCase(comp_uow, None, usuarios=user_uow.users).execute(
        GetCompetitionInviteCardRequestDTO(competition_id=torneo.id)
    )

    assert ficha.personal_invitation_ids == [viva.id]


async def test_reopening_sends_no_email_to_a_personal_invitation(uows):
    """W7"""
    from datetime import datetime

    from src.modules.competition.application.dto.invitation_dto import (
        SendInvitationByEmailRequestDTO,
    )
    from src.modules.competition.application.services.avisos_de_actividad import (
        AvisosDeActividad,
    )
    from src.modules.competition.application.services.reapertura import Reapertura
    from src.modules.competition.application.use_cases.send_invitation_by_email_use_case import (
        SendInvitationByEmailUseCase,
    )
    from src.modules.competition.domain.value_objects.competition_id import CompetitionId

    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana7@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)
    personal = await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(_pide(torneo, ana))
    por_correo = await SendInvitationByEmailUseCase(comp_uow, user_uow).execute(
        SendInvitationByEmailRequestDTO(
            competition_id=torneo.id, inviter_id=ana.id.value, invitee_email="x7@test.com"
        )
    )
    correos = _Correos()
    async with comp_uow:
        competicion = await comp_uow.competitions.find_by_id(CompetitionId(torneo.id))
        invitaciones = [
            await comp_uow.invitations.find_by_id(InvitationId(i.id))
            for i in (personal, por_correo)
        ]
    reapertura = Reapertura(
        comp_uow,
        None,
        lambda: datetime(2026, 12, 15),
        AvisosDeActividad(None),
        correos,
        user_uow,
        usuarios=user_uow.users,
    )

    await reapertura._reenviar(competicion, invitaciones)

    assert [c["to_email"] for c in correos.enviados] == ["x7@test.com"]
