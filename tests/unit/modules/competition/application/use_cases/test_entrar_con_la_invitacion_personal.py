"""
Entrar en un torneo con el enlace personal de una invitación (ADR-067).

| Caso | Situación                                         | Resultado                               |
|------|---------------------------------------------------|-----------------------------------------|
| C1   | Juan entra                                        | Se ata a él y la acepta: inscrito       |
| C2   | Juan otra vez                                     | `already_in`                            |
| C3   | Bea, después                                      | TAKEN                                   |
| C4   | De otro torneo, con correo, o que no existe       | CLOSED                                  |
| C5   | Juan sin género                                   | GenderRequiredError sin atarla: libre, y|
|      |                                                   | Bea entra                               |
| C6   | Anulada por el organizador                        | CLOSED                                  |
| C7   | Torneo lleno                                      | FULL                                    |
| C8   | Quien entra ya está inscrito                      | CLOSED, y la invitación queda libre     |
| C9   | Plazo, draft, equipos formados o una regla que no | CLOSED, y la invitación queda libre     |
|      | se espera                                         |                                         |
| C10  | Doble pulsación: la otra ya la aceptó por él      | `already_in`, sin soltarla              |
| C11  | Al atarla y al soltarla                           | Su número del icono, las dos veces      |
| C12  | Entra con el enlace                               | Su inscripción recuerda el enlace       |
| C13  | Pedro, quitado por el organizador después de      | CLOSED sin atarla; Juan entra. Quitado  |
|      | crearla (C13b: antes)                             | antes, entra                            |
| C14  | Ya vencida (sin marcar)                           | CLOSED sin atarla                       |
| C15  | Torneo con las inscripciones cerradas             | CLOSED sin atarla                       |
| C16  | Juan la aceptó y se retiró                        | CLOSED, no `already_in`                 |
| C17  | El perfil falla al aceptarla, ya atada            | El error, y la invitación libre         |
| C18  | Pasado el plazo de inscripción                    | CLOSED sin atarla                       |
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


class _Buzon:
    def __init__(self):
        self.avisos: list = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)


def _entrar(
    uows, torneo, invitacion_id, quien, buzon=None, enlace=None, responder=None, plazo=None
):
    comp_uow, user_uow = uows
    return ClaimPersonalInvitationUseCase(
        comp_uow,
        responder or RespondToInvitationUseCase(comp_uow, user_uow),
        buzon or _Buzon(),
        user_uow.users,
        plazo,
    ).execute(
        ClaimPersonalInvitationRequestDTO(
            competition_id=torneo.id,
            invitation_id=invitacion_id,
            user_id=quien.id.value,
            invite_link_id=enlace,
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


async def test_enter_free_then_again_then_other_taken(uows):
    """
    C1, C2, C3. Given la invitación personal de «Juan Pérez», libre
    When: Juan entra, otra vez, y luego Bea
    Then: Juan, atada y aceptada (inscrito); otra vez, `already_in`; Bea, TAKEN
    """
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


async def test_enter_wrong_tournament_email_or_unknown_closed(uows):
    """
    C4. Given una invitación de otro torneo, una con correo o una que no existe
    When: Juan entra con ella
    Then: CLOSED
    """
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


async def test_enter_without_gender_raises_and_free(uows):
    """
    C5. Given la invitación personal de «Juan Pérez» y Juan, sin género
    When: Juan entra, y luego Bea
    Then: GenderRequiredError sin atarla: sigue libre, y Bea entra
    """
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan5@test.com", gender=None)
    bea = await _ayudas._create_user(uows[1], email="bea5@test.com")

    with pytest.raises(GenderRequiredError):
        await _entrar(uows, torneo, invitacion.id, juan)
    libre = await _libre(uows, invitacion.id)
    respuesta = await _entrar(uows, torneo, invitacion.id, bea)

    assert libre
    assert respuesta.already_in is False
    assert await _inscrito(uows, torneo, bea)


async def test_enter_cancelled_closed(uows):
    """
    C6. Given una invitación personal anulada por el organizador
    When: Juan entra con ella
    Then: CLOSED
    """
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


async def test_enter_full_tournament_full(uows):
    """
    C7. Given un torneo lleno
    When: Juan entra con su invitación personal
    Then: FULL
    """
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


async def _libre(uows, invitacion_id):
    guardada = await _leer(uows, invitacion_id)
    return guardada.is_pending() and guardada.invitee_user_id is None


async def test_enter_already_enrolled_closed_and_free(uows):
    """
    C8. Given Bea, ya inscrita en el torneo
    When: entra con la invitación personal de Juan
    Then: CLOSED sin atarla ni un momento (ningún número del icono), y la invitación queda libre
    """
    comp_uow, user_uow = uows
    ana, torneo, personal = await _escena(uows)
    juan = await _ayudas._create_user(user_uow, email="juan8@test.com")
    otra = await SendPersonalInvitationUseCase(comp_uow, user_uow).execute(
        SendPersonalInvitationRequestDTO(
            competition_id=torneo.id, inviter_id=ana.id.value, invitee_name="Otro"
        )
    )
    await _entrar(uows, torneo, otra.id, juan)

    buzon = _Buzon()
    with pytest.raises(InvitacionPersonalNoDisponibleError) as error:
        await _entrar(uows, torneo, personal.id, juan, buzon=buzon)

    assert error.value.motivo == "CLOSED"
    assert await _libre(uows, personal.id)
    assert buzon.avisos == []


class _Responde:
    """Un responder que falla con lo que se le diga (o acepta y luego falla)."""

    def __init__(self, error, uows=None, acepta=False):
        self._error, self._uows, self._acepta = error, uows, acepta

    async def execute(self, request):
        if self._acepta:
            comp_uow, _ = self._uows
            async with comp_uow:
                invitacion = await comp_uow.invitations.find_by_id(
                    InvitationId(request.invitation_id)
                )
                invitacion.accept(
                    respondida_por=__import__(
                        "src.modules.user.domain.value_objects.user_id", fromlist=["UserId"]
                    ).UserId(request.user_id)
                )
                await comp_uow.invitations.update(invitacion)
        raise self._error


@pytest.mark.parametrize("error", ["plazo", "draft", "equipos", "otra", "lleno"])
async def test_enter_acceptance_fails_closed_or_full_and_free(uows, error):
    """
    C9. Given aceptarla falla por el plazo, el draft, los equipos, una regla que no se espera o sin plaza
    When: Juan entra
    Then: CLOSED (FULL sin plaza), y la invitación queda libre
    """
    from src.modules.competition.application.services.baja_de_la_competicion import (
        DraftInProgressError,
    )
    from src.modules.competition.application.services.equipos_formados import (
        TeamsFormedError,
    )
    from src.modules.competition.application.services.plazo_de_inscripcion import (
        EnrollmentDeadlinePassedError,
    )
    from src.shared.domain.exceptions.business_rule_violation import BusinessRuleViolation

    errores = {
        "plazo": EnrollmentDeadlinePassedError(),
        "draft": DraftInProgressError("draft"),
        "equipos": TeamsFormedError("equipos"),
        "otra": BusinessRuleViolation("una regla que no se espera"),
        "lleno": __import__(
            "src.modules.competition.domain.exceptions.competition_violations",
            fromlist=["CompetitionFullViolation"],
        ).CompetitionFullViolation("lleno"),
    }
    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email=f"juan9{error}@test.com")

    with pytest.raises(InvitacionPersonalNoDisponibleError) as capturado:
        await _entrar(uows, torneo, invitacion.id, juan, responder=_Responde(errores[error]))

    assert capturado.value.motivo == ("FULL" if error == "lleno" else "CLOSED")
    assert await _libre(uows, invitacion.id)


async def test_enter_accepted_meanwhile_by_him_already_in(uows):
    """
    C10. Given una doble pulsación: la otra ya la aceptó por Juan
    When: esta falla al aceptarla
    Then: `already_in`, sin soltarla
    """
    from src.modules.competition.domain.exceptions.competition_violations import (
        InvalidInvitationStatusViolation,
    )

    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan10@test.com")
    tarde = _Responde(InvalidInvitationStatusViolation("ya aceptada"), uows, acepta=True)

    respuesta = await _entrar(uows, torneo, invitacion.id, juan, responder=tarde)

    assert respuesta.already_in is True
    guardada = await _leer(uows, invitacion.id)
    assert guardada.status is InvitationStatus.ACCEPTED and guardada.is_for_user(juan.id)


async def test_bind_and_unbind_enqueue_his_badge(uows):
    """
    C11. Given la invitación personal de «Juan Pérez»
    When: se ata a Juan y luego se suelta
    Then: su número del icono, las dos veces
    """
    from src.modules.competition.application.services.plazo_de_inscripcion import (
        EnrollmentDeadlinePassedError,
    )

    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan11@test.com")
    buzon = _Buzon()

    with pytest.raises(InvitacionPersonalNoDisponibleError):
        await _entrar(
            uows,
            torneo,
            invitacion.id,
            juan,
            buzon=buzon,
            responder=_Responde(EnrollmentDeadlinePassedError()),
        )

    assert [(a.user_id, a.kind.value) for a in buzon.avisos] == [
        (juan.id, "BADGE"),
        (juan.id, "BADGE"),
    ]


async def test_enter_with_link_enrolment_remembers_it(uows):
    """
    C12. Given el enlace personal de la invitación
    When: Juan entra con él
    Then: su inscripción recuerda el enlace
    """
    from uuid import uuid4 as otro

    _, torneo, invitacion = await _escena(uows)
    juan = await _ayudas._create_user(uows[1], email="juan12@test.com")
    enlace = otro()

    await _entrar(uows, torneo, invitacion.id, juan, enlace=enlace)

    comp_uow, _ = uows
    async with comp_uow:
        inscripcion = await comp_uow.enrollments.find_by_user_and_competition(
            juan.id, CompetitionId(torneo.id)
        )
    assert inscripcion.joined_via_link_id == enlace


async def _quitado(uows, torneo, quien, antes_de=None):
    """Una inscripción de `quien` que el organizador quitó (ahora, o antes de `antes_de`)."""
    from datetime import timedelta

    from src.modules.competition.domain.entities.enrollment import Enrollment
    from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId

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
    from datetime import datetime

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
    from datetime import timedelta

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
