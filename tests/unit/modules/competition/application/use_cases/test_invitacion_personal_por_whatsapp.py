"""
Invitar por WhatsApp a un torneo (ADR-067): una invitación personal, solo con el nombre.

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| W1   | El organizador invita a «Juan» por WhatsApp        | Pendiente, personal, sin correo ni     |
|      |                                                    | cuenta; el organizador ve el nombre    |
| W2   | Dos con el mismo nombre                            | Dos invitaciones (cada una, un sitio)  |
| W3   | No manda correo ni gasta del cupo de correos       | Sin correo; el cupo, intacto           |
| W4   | Otro usuario, también un admin                     | NotCompetitionCreatorError: solo su    |
|      |                                                    | creador, como pedir su enlace          |
| W5   | Los invitados de una personal y una por correo     | Sin error: la personal no lleva correo |
| W6   | La ficha del enlace: una personal caducada         | No cuenta como sitio                   |
| W7   | Al reabrir, una personal que vuelve                | No se le manda correo (no lo tiene);   |
|      |                                                    | a la de correo, sí                     |
| W8   | La ficha del enlace, mirada por Juan inscrito, por | Solo de Juan inscrito (aprobado), que  |
|      | Bea con solicitud y sin sesión                     | ya está; y la lee sin confirmar nada   |
| W10  | Una personal, sin correo                           | Ni correo ni el aviso de «sin correo  |
|      |                                                    | por el tope diario» en el log          |
| W9   | El organizador retira una personal (o una por      | Antes que el torneo, bloquea su enlace |
|      | correo)                                            | y después lo anula; la de correo, nada |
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


async def test_invite_by_name_pending_without_email_nor_quota(uows):
    """
    W1, W3. Given el torneo de Ana
    When: Ana invita a «Juan Pérez» por WhatsApp
    Then: pendiente, personal, sin correo ni cuenta; no se manda correo ni gasta cupo
    """
    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)
    respuesta = await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(_pide(torneo, ana))

    assert respuesta.status == "PENDING"
    assert (respuesta.invitee_email, respuesta.invitee_user_id) == (None, None)
    assert respuesta.invitee_name == "Juan Pérez"
    async with comp_uow:
        guardada = await comp_uow.invitations.find_by_id(InvitationId(respuesta.id))
    assert guardada.is_personal and guardada.invitee_name == "Juan Pérez"


async def test_invite_same_name_twice_two_invitations(uows):
    """
    W2. Given una invitación personal a «Juan Pérez»
    When: Ana invita otra vez al mismo nombre
    Then: dos invitaciones: cada una, un sitio
    """
    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana2@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)
    caso = SendPersonalInvitationUseCase(comp_uow, user_uow)

    una = await caso.execute(_pide(torneo, ana))
    otra = await caso.execute(_pide(torneo, ana))

    assert una.id != otra.id


async def test_invite_not_creator_raises(uows):
    """
    W4. Given el torneo de Ana
    When: otro usuario, también un admin, invita por nombre
    Then: NotCompetitionCreatorError
    """
    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana3@test.com")
    bea = await _ayudas._create_user(user_uow, email="bea3@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)

    with pytest.raises(NotCompetitionCreatorError):
        await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(_pide(torneo, bea))
    # Un admin tampoco: no podría pedir su enlace
    bea._is_admin = True
    with pytest.raises(NotCompetitionCreatorError):
        await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(_pide(torneo, bea))


async def test_count_invitees_personal_and_email_no_error(uows):
    """
    W5. Given una invitación personal y otra por correo
    When: se cuentan sus invitados
    Then: sin error: la personal no lleva correo
    """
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


async def test_card_expired_personal_not_a_place(uows):
    """
    W6. Given una personal vigente y otra caducada
    When: se pide la ficha del enlace
    Then: solo la vigente es un sitio
    """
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

    assert [p.invitation_id for p in ficha.personal_invitations] == [viva.id]


async def test_reopen_personal_invitation_no_email(uows):
    """
    W7. Given una personal y otra por correo, en espera
    When: se reabren las inscripciones
    Then: a la personal no se le manda correo; a la de correo, sí
    """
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


async def test_card_viewer_enrolled_says_so_without_committing(uows):
    """
    W8. Given el torneo de Ana, con Juan inscrito y Bea con su solicitud pendiente
    When: cada uno (y alguien sin sesión) pide la ficha del enlace
    Then: solo la de Juan dice que ya está; y leerla no confirma la transacción de quien
          llama (pedir un enlace personal la lee con el destino bloqueado)
    """
    from src.modules.competition.application.dto.invite_link_entry_dto import (
        GetCompetitionInviteCardRequestDTO,
    )
    from src.modules.competition.application.use_cases.get_competition_invite_card_use_case import (
        GetCompetitionInviteCardUseCase,
    )
    from src.modules.competition.domain.entities.enrollment import Enrollment
    from src.modules.competition.domain.value_objects.competition_id import CompetitionId
    from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId

    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana8@test.com")
    juan = await _ayudas._create_user(user_uow, email="juan8@test.com")
    bea = await _ayudas._create_user(user_uow, email="bea8@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)
    async with comp_uow:
        await comp_uow.enrollments.add(
            Enrollment.direct_enroll(EnrollmentId.generate(), CompetitionId(torneo.id), juan.id)
        )
        await comp_uow.enrollments.add(
            Enrollment.request(EnrollmentId.generate(), CompetitionId(torneo.id), bea.id)
        )
    caso = GetCompetitionInviteCardUseCase(comp_uow, None, usuarios=user_uow.users)
    comp_uow.committed = False

    vistas = [
        (
            await caso.execute(
                GetCompetitionInviteCardRequestDTO(
                    competition_id=torneo.id, viewer_id=quien.id.value if quien else None
                )
            )
        ).viewer_enrolled
        for quien in (juan, bea, None)
    ]

    assert vistas == [True, False, False]
    assert comp_uow.committed is False


class _Enlaces:
    def __init__(self):
        self.orden: list = []

    async def bloquea_el_de_la_invitacion(self, competition_id, invitation_id):
        self.orden.append(("bloquea", invitation_id))

    async def anula_el_de_la_invitacion(self, competition_id, invitation_id):
        self.orden.append(("anula", invitation_id))


@pytest.mark.parametrize("personal", [True, False])
async def test_cancel_personal_invitation_revokes_its_link(uows, personal):
    """
    W9. Given una invitación personal de Ana (o una por correo)
    When: Ana la retira
    Then: la personal: antes de bloquear el torneo, bloquea su enlace; retirada, lo anula.
          La de correo, ni lo uno ni lo otro
    """
    from src.modules.competition.application.dto.invitation_dto import (
        SendInvitationByEmailRequestDTO,
    )
    from src.modules.competition.application.use_cases.cancel_invitation_use_case import (
        CancelInvitationUseCase,
    )
    from src.modules.competition.application.use_cases.send_invitation_by_email_use_case import (
        SendInvitationByEmailUseCase,
    )

    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana9@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)
    if personal:
        invitacion = await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(
            _pide(torneo, ana)
        )
    else:
        invitacion = await SendInvitationByEmailUseCase(comp_uow, user_uow).execute(
            SendInvitationByEmailRequestDTO(
                competition_id=torneo.id, inviter_id=ana.id.value, invitee_email="x9@test.com"
            )
        )
    enlaces = _Enlaces()
    bloqueos: list = []
    original = comp_uow.competitions.find_by_id_for_update

    async def apunta(competition_id):
        enlaces.orden.append(("torneo", None))
        bloqueos.append(competition_id)
        return await original(competition_id)

    comp_uow.competitions.find_by_id_for_update = apunta

    await CancelInvitationUseCase(comp_uow, usuarios=user_uow.users, enlaces=enlaces).execute(
        invitacion.id, ana.id.value
    )

    if personal:
        assert enlaces.orden == [
            ("bloquea", invitacion.id),
            ("torneo", None),
            ("anula", invitacion.id),
        ]
    else:
        assert enlaces.orden == [("torneo", None)]


async def test_invite_by_name_no_email_warning(uows, caplog):
    """
    W10. Given el torneo de Ana
    When: Ana invita a «Juan» por WhatsApp
    Then: ni correo ni el aviso de «creada sin correo por el tope diario»: no lleva correo
    """
    import logging

    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email="ana10@test.com")
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)

    with caplog.at_level(logging.WARNING):
        await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(_pide(torneo, ana))

    assert "created without email" not in caplog.text
