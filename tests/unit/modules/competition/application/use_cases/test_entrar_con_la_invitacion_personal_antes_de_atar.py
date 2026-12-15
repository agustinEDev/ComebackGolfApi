"""
Entrar en un torneo con el enlace personal de una invitación (ADR-067): lo que se mira antes
de atarla, y lo que la suelta si falla después.

| Caso | Situación                                         | Resultado                               |
|------|---------------------------------------------------|-----------------------------------------|
| C13  | Pedro, quitado por el organizador después de      | CLOSED sin atarla; Juan entra. Quitado  |
|      | crearla (C13b: antes)                             | antes, entra                            |
| C14  | Ya vencida (sin marcar)                           | CLOSED sin atarla                       |
| C15  | Torneo con las inscripciones cerradas             | CLOSED sin atarla                       |
| C16  | Juan la aceptó y se retiró                        | CLOSED, no `already_in`                 |
| C17  | El perfil falla al aceptarla, ya atada            | El error, y la invitación libre         |
| C18  | Pasado el plazo de inscripción                    | CLOSED sin atarla                       |
| C19  | Aceptarla falla por algo inesperado (la BD, un    | El mismo error, y la invitación libre   |
|      | NotInviteeError, una cancelación)                 |                                         |
| C21  | Y soltarla también falla                          | Sale el error de aceptarla, no el de    |
|      |                                                   | soltarla                                |
| C22  | Falla recordar el enlace tras aceptarla           | Al reintentar, `already_in` y la        |
|      |                                                   | inscripción ya recuerda el enlace       |
| C23  | Sin plaza, cerrada o perfil, y soltarla falla     | Sale FULL, CLOSED o el del perfil, no   |
|      |                                                   | el de soltarla                          |
| C20  | Al organizador le rechaza la solicitud entre      | CLOSED: libre y pendiente para Juan (no |
|      | atarla y aceptarla                                | se retira como superada)                |
"""

import asyncio
from datetime import datetime, timedelta

import pytest

from src.modules.competition.application.dto.invitation_dto import (
    SendPersonalInvitationRequestDTO,
)
from src.modules.competition.application.exceptions import InvitacionPersonalNoDisponibleError
from src.modules.competition.application.services.genero_obligatorio import GenderRequiredError
from src.modules.competition.application.use_cases.respond_to_invitation_use_case import (
    RespondToInvitationUseCase,
)
from src.modules.competition.application.use_cases.send_personal_invitation_use_case import (
    SendPersonalInvitationUseCase,
)
from src.modules.competition.domain.entities.enrollment import Enrollment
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
from tests.unit.modules.competition.application.use_cases.test_entrar_con_la_invitacion_personal import (
    _ayudas,
    _Buzon,
    _entrar,
    _escena,
    _leer,
    _libre,
    _Responde,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
def uows():
    return CompetitionInMemoryUoW(), UserInMemoryUoW()


async def _quitado(uows, torneo, quien, antes_de=None):
    """Una inscripción de `quien` que el organizador quitó (ahora, o antes de `antes_de`)."""

    comp_uow, _ = uows
    inscripcion = Enrollment.direct_enroll(
        EnrollmentId.generate(), CompetitionId(torneo.id), quien.id
    )
    inscripcion.quitar_por_el_organizador()
    if antes_de is not None:
        inscripcion._removed_at = antes_de - timedelta(minutes=1)
    async with comp_uow:
        await comp_uow.enrollments.add(inscripcion)


async def test_enter_removed_after_the_invitation_closed_and_free(uows):
    """
    C13. Given la invitación personal de «Juan» y Pedro, a quien el organizador quitó
         después de crearla
    When: Pedro entra con su enlace
    Then: CLOSED sin atarla: sigue libre, y Juan entra
    """
    _, torneo, invitacion = await _escena(uows)
    pedro = await _ayudas._create_user(uows[1], email="pedro13@test.com")
    juan = await _ayudas._create_user(uows[1], email="juan13@test.com")
    await _quitado(uows, torneo, pedro)

    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, pedro)

    assert error.value.motivo == "CLOSED"
    assert await _libre(uows, invitacion.id)
    assert (await _entrar(uows, torneo, invitacion.id, juan)).already_in is False


async def test_enter_removed_before_the_invitation_enters(uows):
    """
    C13b. Given Pedro, quitado ANTES de crear la invitación personal
    When: entra con su enlace
    Then: entra: es una invitación de después (`removed_at`, ADR-066)
    """
    comp_uow, user_uow = uows
    ana, torneo, _ = await _escena(uows)
    pedro = await _ayudas._create_user(user_uow, email="pedro13b@test.com")

    await _quitado(uows, torneo, pedro, antes_de=datetime(2026, 1, 1))
    nueva = await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(
        SendPersonalInvitationRequestDTO(
            competition_id=torneo.id, inviter_id=ana.id.value, invitee_name="Pedro"
        )
    )

    respuesta = await _entrar(uows, torneo, nueva.id, pedro)

    assert respuesta.already_in is False


async def test_enter_expired_closed_and_untouched(uows):
    """
    C14. Given una invitación personal ya vencida (sin marcar aún)
    When: Juan entra con su enlace
    Then: CLOSED sin atarla
    """

    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan14@test.com")
    comp_uow, _ = uows
    async with comp_uow:
        vieja = await comp_uow.invitations.find_by_id(InvitationId(invitacion.id))
        vieja._expires_at = vieja.created_at - timedelta(minutes=1)
        await comp_uow.invitations.update(vieja)

    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, juan)

    assert error.value.motivo == "CLOSED"
    assert (await _leer(uows, invitacion.id)).invitee_user_id is None


async def test_enter_tournament_not_open_closed_and_free(uows):
    """
    C15. Given el torneo con las inscripciones cerradas (y la invitación aún pendiente)
    When: Juan entra con su enlace
    Then: CLOSED sin atarla
    """
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan15@test.com")
    comp_uow, _ = uows
    async with comp_uow:
        competicion = await comp_uow.competitions.find_by_id(CompetitionId(torneo.id))
        competicion.close_enrollments()
        await comp_uow.competitions.update(competicion)

    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, juan)

    assert error.value.motivo == "CLOSED"
    assert await _libre(uows, invitacion.id)


async def test_enter_accepted_but_withdrawn_closed(uows):
    """
    C16. Given Juan aceptó su invitación personal y luego se retiró del torneo
    When: vuelve a entrar con el enlace
    Then: CLOSED, no `already_in`
    """
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan16@test.com")
    await _entrar(uows, torneo, invitacion.id, juan)
    comp_uow, _ = uows
    async with comp_uow:
        suya = await comp_uow.enrollments.find_by_user_and_competition(
            juan.id, CompetitionId(torneo.id)
        )
        suya.withdraw()
        await comp_uow.enrollments.update(suya)

    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, juan)

    assert error.value.motivo == "CLOSED"


async def test_enter_profile_fails_after_binding_unbinds(uows):
    """
    C17. Given la invitación personal de «Juan», y su perfil, que deja de valer entre
         atarla y aceptarla
    When: Juan entra
    Then: GenderRequiredError, y la invitación vuelve a estar libre
    """
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan17@test.com")

    with pytest.raises(GenderRequiredError):
        await _entrar(uows, torneo, invitacion.id, juan, responder=_Responde(GenderRequiredError()))

    assert await _libre(uows, invitacion.id)


async def test_enter_deadline_passed_closed_and_free(uows):
    """
    C18. Given el torneo con el plazo de inscripción vencido (aún abierto)
    When: Juan entra con su enlace personal
    Then: CLOSED sin atarla ni avisar a su icono
    """
    from src.modules.competition.application.services.plazo_de_inscripcion import (
        EnrollmentDeadlinePassedError,
    )

    class _Vencido:
        async def exigir_abierto(self, competition):
            raise EnrollmentDeadlinePassedError()

    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan18@test.com")
    buzon = _Buzon()

    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, juan, buzon=buzon, plazo=_Vencido())

    assert error.value.motivo == "CLOSED"
    assert await _libre(uows, invitacion.id)
    assert buzon.avisos == []


@pytest.mark.parametrize("error", ["bd", "no_es_suya", "cancelada"])
async def test_enter_unexpected_failure_reraises_and_free(uows, error):
    """
    C19. Given la invitación personal de «Juan», y aceptarla falla por algo que no se espera
         (la base de datos, que no sea suya, o la petición cancelada)
    When: Juan entra
    Then: el mismo error, y la invitación vuelve a estar libre
    """
    from src.modules.competition.application.exceptions import NotInviteeError

    errores = {
        "bd": RuntimeError("Base de datos caída"),
        "no_es_suya": NotInviteeError("x"),
        "cancelada": asyncio.CancelledError(),
    }
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email=f"juan19{error}@test.com")

    with pytest.raises(type(errores[error])):
        await _entrar(uows, torneo, invitacion.id, juan, responder=_Responde(errores[error]))

    assert await _libre(uows, invitacion.id)


async def test_enter_request_rejected_meanwhile_closed_and_free(uows, caplog):
    """
    C20. Given la invitación personal de «Juan» y Pedro, con su solicitud pendiente
    When: Pedro entra y, ya atada a él y antes de aceptarla, el organizador le rechaza la
          solicitud
    Then: CLOSED, y la invitación sigue pendiente y libre para Juan (no se retira como
          superada): Juan entra. Es un caso esperado: nada en el log
    """
    comp_uow, user_uow = uows
    _, torneo, invitacion = await _escena(uows)
    pedro = await _ayudas._create_user(user_uow, email="pedro20@test.com")
    juan = await _ayudas._create_user(user_uow, email="juan20@test.com")
    solicitud = Enrollment.request(EnrollmentId.generate(), CompetitionId(torneo.id), pedro.id)
    async with comp_uow:
        await comp_uow.enrollments.add(solicitud)
    de_verdad = RespondToInvitationUseCase(comp_uow, user_uow)

    class _RechazaAntes:
        async def execute(self, request):
            async with comp_uow:
                suya = await comp_uow.enrollments.find_by_user_and_competition(
                    pedro.id, CompetitionId(torneo.id)
                )
                suya.rechazar_por_el_organizador()
                await comp_uow.enrollments.update(suya)
            return await de_verdad.execute(request)

    with caplog.at_level("WARNING"), pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, invitacion.id, pedro, responder=_RechazaAntes())

    guardada = await _leer(uows, invitacion.id)
    assert error.value.motivo == "CLOSED"
    assert guardada.status is InvitationStatus.PENDING
    assert guardada.invitee_user_id is None
    assert (await _entrar(uows, torneo, invitacion.id, juan)).already_in is False
    assert "could not be accepted" not in caplog.text


async def test_enter_unbinding_also_fails_original_error(uows, monkeypatch):
    """
    C21. Given aceptarla falla por la base de datos, y soltarla falla también
    When: Juan entra
    Then: sale el error de aceptarla (el de soltarla solo se apunta)
    """
    from src.modules.competition.application.use_cases.claim_personal_invitation_use_case import (
        ClaimPersonalInvitationUseCase,
    )

    async def falla_al_soltar(self, invitacion_id, user_id):
        raise ValueError("también caída")

    monkeypatch.setattr(ClaimPersonalInvitationUseCase, "_la_suelta", falla_al_soltar)
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan21@test.com")

    with pytest.raises(RuntimeError):
        await _entrar(uows, torneo, invitacion.id, juan, responder=_Responde(RuntimeError("caída")))


async def test_enter_remembering_link_fails_retry_already_in_and_remembers(uows, monkeypatch):
    """
    C22. Given Juan entra y, ya aceptada, falla recordar el enlace en su inscripción
    When: vuelve a entrar con el mismo enlace
    Then: `already_in`, y su inscripción ya recuerda el enlace
    """
    from uuid import uuid4

    from src.modules.competition.application.use_cases.claim_personal_invitation_use_case import (
        ClaimPersonalInvitationUseCase,
    )

    original = ClaimPersonalInvitationUseCase._recuerda_el_enlace

    async def falla(self, request, user_id):
        raise RuntimeError("Base de datos caída")

    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan22@test.com")
    enlace = uuid4()
    monkeypatch.setattr(ClaimPersonalInvitationUseCase, "_recuerda_el_enlace", falla)
    with pytest.raises(RuntimeError):
        await _entrar(uows, torneo, invitacion.id, juan, enlace=enlace)
    monkeypatch.setattr(ClaimPersonalInvitationUseCase, "_recuerda_el_enlace", original)

    otra_vez = await _entrar(uows, torneo, invitacion.id, juan, enlace=enlace)

    comp_uow, _ = uows
    async with comp_uow:
        suya = await comp_uow.enrollments.find_by_user_and_competition(
            juan.id, CompetitionId(torneo.id)
        )
    assert otra_vez.already_in is True
    assert suya.joined_via_link_id == enlace


@pytest.mark.parametrize("caso", ["lleno", "cerrada", "perfil"])
async def test_enter_fails_and_unbinding_fails_original_reason(uows, monkeypatch, caso):
    """
    C23. Given aceptarla falla sin plaza, por algo que la cierra o por el perfil, y soltarla
         falla también
    When: Juan entra
    Then: sale FULL, CLOSED o el error del perfil (el de soltarla solo se apunta)
    """
    from src.modules.competition.application.services.equipos_formados import TeamsFormedError
    from src.modules.competition.application.use_cases.claim_personal_invitation_use_case import (
        ClaimPersonalInvitationUseCase,
    )
    from src.modules.competition.domain.exceptions.competition_violations import (
        CompetitionFullViolation,
    )

    async def falla_al_soltar(self, invitacion_id, user_id):
        raise ValueError("también caída")

    monkeypatch.setattr(ClaimPersonalInvitationUseCase, "_la_suelta", falla_al_soltar)
    errores = {
        "lleno": CompetitionFullViolation("lleno"),
        "cerrada": TeamsFormedError("equipos"),
        "perfil": GenderRequiredError(),
    }
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email=f"juan23{caso}@test.com")

    with pytest.raises((InvitacionPersonalNoDisponibleError, GenderRequiredError)) as error:
        await _entrar(uows, torneo, invitacion.id, juan, responder=_Responde(errores[caso]))

    if caso == "perfil":
        assert isinstance(error.value, GenderRequiredError)
    else:
        assert error.value.motivo == ("FULL" if caso == "lleno" else "CLOSED")
