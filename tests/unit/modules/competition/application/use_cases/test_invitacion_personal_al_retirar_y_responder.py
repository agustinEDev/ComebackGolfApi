"""
Una invitación personal (ADR-067) cuando se retira, se rechaza a quien la tenía atada, se
responde o se mira si se aceptaría (CodeRabbit en la PR #172).

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| X1   | El organizador retira una personal ya aceptada     | Error de estado, y su enlace NO se     |
|      |                                                    | anula; una caducada, sí                |
| X2   | Rechazar la solicitud de Pedro, con una personal   | Se suelta (sigue pendiente, libre) y   |
|      | atada a él; y una por correo suya                  | su número; la de correo, retirada      |
| X3   | Al aceptarla, la personal se suelta entre la       | NotInviteeError: no entra              |
|      | primera lectura y la bloqueada                     |                                        |
| X4   | Si una personal se aceptaría ahora                 | Abierta sin equipos o con equipos que  |
|      |                                                    | se deshacen; cerrada con draft abierto,|
|      |                                                    | equipos con partidos, fuera de plazo o |
|      |                                                    | sin estar abierto el torneo            |
| X5   | La ficha del enlace                                | Las personales sin plaza, aparte; y el |
|      |                                                    | estado de una personal, con sus reglas |
|      |                                                    | aunque el grupo esté cerrado           |
| X6   | Se encolan los números de lo retirado, con una     | También el de quien la tenía atada     |
|      | personal soltada                                   |                                        |
"""

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.enrollment_dto import HandleEnrollmentRequestDTO
from src.modules.competition.application.dto.invitation_dto import (
    ClaimPersonalInvitationRequestDTO,
    RespondInvitationRequestDTO,
    SendInvitationByEmailRequestDTO,
    SendPersonalInvitationRequestDTO,
)
from src.modules.competition.application.exceptions import NotInviteeError
from src.modules.competition.application.use_cases.cancel_invitation_use_case import (
    CancelInvitationUseCase,
)
from src.modules.competition.application.use_cases.claim_personal_invitation_use_case import (
    ClaimPersonalInvitationUseCase,
)
from src.modules.competition.application.use_cases.handle_enrollment_use_case import (
    HandleEnrollmentUseCase,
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
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.exceptions.competition_violations import (
    InvalidInvitationStatusViolation,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as CompetitionInMemoryUoW,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as UserInMemoryUoW,
)
from tests.unit.modules.competition.application.use_cases.test_respond_to_invitation_use_case import (
    TestRespondToInvitationUseCase as _Ayudas,
)

pytestmark = pytest.mark.asyncio

_ayudas = _Ayudas()


@pytest.fixture
def uows():
    return CompetitionInMemoryUoW(), UserInMemoryUoW()


async def _escena(uows, correo):
    comp_uow, user_uow = uows
    ana = await _ayudas._create_user(user_uow, email=correo)
    torneo = await _ayudas._create_active_competition(comp_uow, ana.id)
    invitacion = await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(
        SendPersonalInvitationRequestDTO(
            competition_id=torneo.id, inviter_id=ana.id.value, invitee_name="Juan Pérez"
        )
    )
    return ana, torneo, invitacion


async def _leer(uows, invitacion_id):
    comp_uow, _ = uows
    async with comp_uow:
        return await comp_uow.invitations.find_by_id(InvitationId(invitacion_id))


class _Enlaces:
    def __init__(self):
        self.anulados: list = []

    async def bloquea_el_de_la_invitacion(self, competition_id, invitation_id):
        return None

    async def anula_el_de_la_invitacion(self, competition_id, invitation_id):
        self.anulados.append(invitation_id)


class _Buzon:
    def __init__(self):
        self.avisos: list = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)


@pytest.mark.parametrize("como", ["aceptada", "caducada"])
async def test_cancel_accepted_keeps_link_expired_revokes(uows, como):
    """
    X1. Given una invitación personal ya aceptada por Juan (o ya caducada)
    When: Ana la retira
    Then: error de estado; la aceptada conserva su enlace (es el de quien entró con él), la
          caducada lo pierde
    """
    comp_uow, user_uow = uows
    ana, torneo, invitacion = await _escena(uows, f"ana-x1{como}@test.com")
    if como == "aceptada":
        juan = await _ayudas._create_user(user_uow, email="juan-x1@test.com")
        await ClaimPersonalInvitationUseCase(
            comp_uow, RespondToInvitationUseCase(comp_uow, user_uow), _Buzon(), user_uow.users, None
        ).execute(
            ClaimPersonalInvitationRequestDTO(
                competition_id=torneo.id,
                invitation_id=invitacion.id,
                user_id=juan.id.value,
                invite_link_id=uuid4(),
            )
        )
    else:
        async with comp_uow:
            vieja = await comp_uow.invitations.find_by_id(InvitationId(invitacion.id))
            vieja._expires_at = vieja.created_at - timedelta(minutes=1)
            await comp_uow.invitations.update(vieja)
    enlaces = _Enlaces()

    with pytest.raises(InvalidInvitationStatusViolation):
        await CancelInvitationUseCase(comp_uow, usuarios=user_uow.users, enlaces=enlaces).execute(
            invitacion.id, ana.id.value
        )

    assert enlaces.anulados == ([] if como == "aceptada" else [invitacion.id])


@pytest.mark.parametrize("con_correo", [True, False])
async def test_reject_request_unbinds_personal_retires_email_one(uows, con_correo):
    """
    X2. Given Pedro, con su solicitud pendiente, una invitación personal atada a él (la
        estaba usando su enlace) y, o no, otra por correo a su cuenta
    When: Ana le rechaza la solicitud (REJECT)
    Then: la personal se suelta (pendiente y libre) y se encola su número; la de correo se
          retira
    """
    comp_uow, user_uow = uows
    ana, torneo, personal = await _escena(uows, f"ana-x2{con_correo}@test.com")
    pedro = await _ayudas._create_user(user_uow, email=f"pedro-x2{con_correo}@test.com")
    por_correo = await SendInvitationByEmailUseCase(comp_uow, user_uow).execute(
        SendInvitationByEmailRequestDTO(
            competition_id=torneo.id, inviter_id=ana.id.value, invitee_email="otra-x2@test.com"
        )
    )
    solicitud = Enrollment.request(EnrollmentId.generate(), CompetitionId(torneo.id), pedro.id)
    async with comp_uow:
        atada = await comp_uow.invitations.find_by_id(InvitationId(personal.id))
        atada.bind_to(pedro.id)
        await comp_uow.invitations.update(atada)
        if con_correo:
            correo = await comp_uow.invitations.find_by_id(InvitationId(por_correo.id))
            correo._invitee_user_id = pedro.id
            await comp_uow.invitations.update(correo)
        await comp_uow.enrollments.add(solicitud)
    buzon = _Buzon()

    await HandleEnrollmentUseCase(comp_uow, user_uow.users, buzon=buzon).execute(
        HandleEnrollmentRequestDTO(enrollment_id=solicitud.id.value, action="REJECT"), ana.id
    )

    suelta = await _leer(uows, personal.id)
    retirada = await _leer(uows, por_correo.id)
    assert (suelta.status, suelta.invitee_user_id) == (InvitationStatus.PENDING, None)
    assert retirada.status is (
        InvitationStatus.CANCELLED if con_correo else InvitationStatus.PENDING
    )
    assert pedro.id in {a.user_id for a in buzon.avisos}


async def test_accept_unbound_meanwhile_not_invitee(uows):
    """
    X3. Given una invitación personal atada a Juan
    When: Juan la acepta y, entre la primera lectura y la bloqueada, se suelta
    Then: NotInviteeError, y Juan no queda inscrito
    """
    comp_uow, user_uow = uows
    _, torneo, invitacion = await _escena(uows, "ana-x3@test.com")
    juan = await _ayudas._create_user(user_uow, email="juan-x3@test.com")
    async with comp_uow:
        atada = await comp_uow.invitations.find_by_id(InvitationId(invitacion.id))
        atada.bind_to(juan.id)
        await comp_uow.invitations.update(atada)
    original = comp_uow.invitations.find_by_id_for_update
    llamadas = []

    async def se_suelta_en_la_bloqueada(invitation_id):
        llamadas.append(invitation_id)
        leida = await original(invitation_id)
        # La tercera: la de la fase 2, ya con su fila bloqueada
        if len(llamadas) == 3:
            leida.unbind_from(juan.id)
        return leida

    comp_uow.invitations.find_by_id_for_update = se_suelta_en_la_bloqueada

    with pytest.raises(NotInviteeError):
        await RespondToInvitationUseCase(comp_uow, user_uow).execute(
            RespondInvitationRequestDTO(
                invitation_id=invitacion.id, user_id=juan.id.value, action="ACCEPT"
            )
        )

    async with comp_uow:
        suya = await comp_uow.enrollments.find_by_user_and_competition(
            juan.id, CompetitionId(torneo.id)
        )
    assert suya is None


class _Sala(SimpleNamespace):
    pass


@pytest.mark.parametrize(
    ("caso", "abierta"),
    [
        ("libre", True),
        ("equipos_deshacibles", True),
        ("equipos_con_partidos", False),
        ("draft_abierto", False),
        ("draft_terminado", True),
        ("fuera_de_plazo", False),
        ("cerrado", False),
    ],
)
async def test_personal_open_by_invitation_rules(monkeypatch, caso, abierta):
    """
    X4. Given un torneo en cada situación
    When: se mira si una invitación personal se aceptaría ahora
    Then: con las reglas de aceptar una invitación (no las del enlace de grupo)
    """
    from src.modules.competition.application.services import puerta_del_enlace as puerta
    from src.modules.competition.domain.value_objects.competition_status import (
        CompetitionStatus,
    )
    from src.modules.competition.domain.value_objects.draft_status import DraftStatus

    salas = {
        "draft_abierto": _Sala(status=DraftStatus.IN_PROGRESS),
        "draft_terminado": _Sala(status=DraftStatus.COMPLETED),
    }
    equipos = caso.startswith("equipos")

    async def la_sala(_id):
        return salas.get(caso)

    async def los_equipos(_id):
        return object() if equipos else None

    async def deshacible(_uow, _competicion):
        return object() if caso == "equipos_deshacibles" else None

    async def vencido(_competicion):
        return caso == "fuera_de_plazo"

    monkeypatch.setattr(puerta.TeamAssignmentWriter, "deshacible", staticmethod(deshacible))
    uow = SimpleNamespace(
        drafts=SimpleNamespace(find_by_competition=la_sala),
        team_assignments=SimpleNamespace(find_by_competition=los_equipos),
    )
    competicion = SimpleNamespace(
        id=CompetitionId(uuid4()),
        status=CompetitionStatus.CLOSED if caso == "cerrado" else CompetitionStatus.ACTIVE,
    )

    resultado = await puerta.abierta_a_la_invitacion(
        uow, SimpleNamespace(vencido=vencido), competicion
    )

    assert resultado is abierta


async def test_card_no_room_personal_apart_and_personal_state(uows, monkeypatch):
    """
    X5. Given el torneo de Ana con una personal pendiente y otra que se quedó sin plaza
    When: se pide la ficha del enlace
    Then: la sin plaza sale aparte (no es un sitio) y la personal se aceptaría: OPEN, con
          sus reglas (aunque el enlace de grupo esté cerrado)
    """
    from src.modules.competition.application.use_cases import (
        get_competition_invite_card_use_case as caso,
    )

    async def cerrada(*_):
        return False

    monkeypatch.setattr(caso, "abierta_al_enlace", cerrada)
    from src.modules.competition.application.dto.invite_link_entry_dto import (
        GetCompetitionInviteCardRequestDTO,
    )
    from src.modules.competition.application.use_cases.get_competition_invite_card_use_case import (
        GetCompetitionInviteCardUseCase,
    )

    comp_uow, user_uow = uows
    ana, torneo, pendiente = await _escena(uows, "ana-x5@test.com")
    sin_plaza = await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(
        SendPersonalInvitationRequestDTO(
            competition_id=torneo.id, inviter_id=ana.id.value, invitee_name="Eva"
        )
    )
    async with comp_uow:
        llena = await comp_uow.invitations.find_by_id(InvitationId(sin_plaza.id))
        llena.reject_for_no_room()
        await comp_uow.invitations.update(llena)

    ficha = await GetCompetitionInviteCardUseCase(comp_uow, None, usuarios=user_uow.users).execute(
        GetCompetitionInviteCardRequestDTO(competition_id=torneo.id)
    )

    assert ficha.no_room_personal_invitations == [sin_plaza.id]
    assert [p.invitation_id for p in ficha.personal_invitations] == [pendiente.id]
    assert (ficha.state, ficha.personal_state) == ("CLOSED", "OPEN")


async def test_enqueue_numbers_includes_unbound_account():
    """
    X6. Given lo retirado al quitar a alguien, con una personal que se le soltó
    When: se encolan los números
    Then: también el de quien la tenía atada (ya no le cuenta)
    """
    from src.modules.competition.application.services.retirar_la_invitacion import (
        InvitacionRetirada,
        encolar_sus_numeros,
    )
    from src.modules.user.domain.value_objects.user_id import UserId

    juan = UserId(uuid4())
    buzon = _Buzon()

    class _SinUsuarios:
        async def find_by_ids(self, _ids):
            return []

        async def find_by_emails(self, _correos):
            return []

    await encolar_sus_numeros(
        buzon,
        _SinUsuarios(),
        [InvitacionRetirada(SimpleNamespace(), False, False, False, soltada_de=juan)],
    )

    assert [a.user_id for a in buzon.avisos] == [juan]
