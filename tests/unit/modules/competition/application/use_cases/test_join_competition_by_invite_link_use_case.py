"""
Entrar en un torneo con el enlace de invitación (ADR-066): las reglas de aceptar una
invitación, sin pedir el correo verificado.

| Caso | Situación                                         | Resultado                              |
|------|---------------------------------------------------|----------------------------------------|
| J1   | Torneo abierto con sitio                          | APPROVED con el enlace; ya inscrito y  |
|      |                                                   | el número del organizador              |
| J2   | Ya estaba aprobado                                | Idempotente: `already_in`, sin cambios |
| J3   | Tenía su solicitud (REQUESTED)                    | Aprobada con el enlace                 |
| J4   | Tenía una inscripción INVITED                     | Aprobada con el enlace                 |
| J5   | Tenía una invitación pendiente                    | Queda aceptada y se retira su aviso    |
| J6   | Se retiró antes                                   | Su fila se reutiliza, con el enlace    |
| J7   | Lleno                                             | No disponible: FULL                    |
| J8   | Inscripciones cerradas                            | No disponible: CLOSED                  |
| J9   | Sin género                                        | GenderRequiredError                    |
| J10  | Stableford y sin hándicap                         | HandicapRequiredError                  |
| J11  | El torneo no existe                               | CompetitionNotFoundError               |
| J12  | Le quitó o rechazó el organizador                 | No disponible: CLOSED                  |
| J13  | Equipos formados                                  | CLOSED; los equipos se quedan          |
| R1   | Enlace que pide aprobar cada entrada              | Solicitud REQUESTED con el enlace; no  |
|      |                                                   | ocupa plaza; número del organizador    |
| R2   | Pulsar otra vez                                   | La misma solicitud: `already_in`       |
| R3   | Pidiendo aprobación, lleno / quitado / sin género | FULL / CLOSED / GenderRequiredError,   |
|      |                                                   | sin crear la solicitud                 |
| R4   | Pidiendo aprobación, ya invitado                  | Entra directo: le invitó el organizador|
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.competition_dto import (
    CreateCompetitionRequestDTO,
    StrokePlaySettingsDTO,
)
from src.modules.competition.application.dto.invite_link_entry_dto import (
    JoinCompetitionByLinkRequestDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    EntradaPorEnlaceNoDisponibleError,
)
from src.modules.competition.application.services.genero_obligatorio import GenderRequiredError
from src.modules.competition.application.services.handicap_obligatorio import (
    HandicapRequiredError,
)
from src.modules.competition.application.use_cases.create_competition_use_case import (
    CreateCompetitionUseCase,
)
from src.modules.competition.application.use_cases.join_competition_by_invite_link_use_case import (
    JoinCompetitionByInviteLinkUseCase,
)
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.entities.team_assignment import TeamAssignment
from src.modules.competition.domain.services.location_builder import LocationBuilder
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.competition.domain.value_objects.team_assignment_mode import TeamAssignmentMode
from src.modules.competition.domain.value_objects.visibility import Visibility
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.gender import Gender

pytestmark = pytest.mark.asyncio


class _Usuarios:
    """Perfiles: género y hándicap a elección, sin correo verificado."""

    def __init__(self):
        self.perfiles: dict[UserId, tuple[Gender | None, float | None]] = {}
        # Correo (y si está verificado) de quien lo tenga
        self.correos: dict[UserId, tuple[str, bool]] = {}
        self.bloqueadas: list[UserId] = []
        self.inactivos: set[UserId] = set()

    def alta(self, gender=Gender.MALE, handicap: float | None = 12.0) -> UserId:
        user_id = UserId(uuid4())
        self.perfiles[user_id] = (gender, handicap)
        return user_id

    def _perfil(self, user_id):
        gender, handicap = self.perfiles[user_id]
        return SimpleNamespace(
            id=user_id,
            gender=gender,
            handicap=None if handicap is None else SimpleNamespace(value=handicap),
            email=(
                SimpleNamespace(value=self.correos[user_id][0]) if user_id in self.correos else None
            ),
            email_verified=self.correos.get(user_id, ("", False))[1],
            display_name_or_legal=lambda _real=False: "Jugador",
            country_code=None,
            is_active=user_id not in self.inactivos,
        )

    async def find_by_id(self, user_id):
        return self._perfil(user_id) if user_id in self.perfiles else None

    async def find_by_ids(self, ids):
        return [self._perfil(i) for i in ids if i in self.perfiles]

    async def find_by_emails(self, _emails):
        return []

    async def lock_active(self, user_id):
        self.bloqueadas.append(user_id)
        return user_id in self.perfiles


class _Buzon:
    def __init__(self):
        self.avisos: list = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)


class _Escena:
    def __init__(self):
        self.uow = InMemoryUnitOfWork()
        self.usuarios = _Usuarios()
        self.creador = self.usuarios.alta()
        self.actividad = AsyncMock()
        self.buzon = _Buzon()
        self.enlace = uuid4()

    async def torneo(self, tipo="RYDER_CUP", max_players=24, **mas) -> CompetitionId:
        extra: dict = {"tournament_type": tipo, **mas}
        if tipo != "RYDER_CUP":
            extra["stroke_play"] = StrokePlaySettingsDTO(category_limits=[Decimal("12.0")])
        creado = await CreateCompetitionUseCase(
            self.uow, LocationBuilder(self.uow.countries), self.usuarios
        ).execute(
            CreateCompetitionRequestDTO(
                name="Copa de Invierno",
                start_date=date(2030, 12, 20),
                end_date=date(2030, 12, 20),
                main_country="ES",
                play_mode="HANDICAP",
                max_players=max_players,
                **extra,
            ),
            self.creador,
        )
        return CompetitionId(creado.id)

    def caso(self) -> JoinCompetitionByInviteLinkUseCase:
        return JoinCompetitionByInviteLinkUseCase(
            self.uow,
            SimpleNamespace(users=self.usuarios),
            actividad=self.actividad,
            buzon=self.buzon,
        )

    async def entrar(self, torneo: CompetitionId, user_id: UserId, aprobar: bool = False):
        return await self.caso().execute(
            JoinCompetitionByLinkRequestDTO(
                competition_id=torneo.value,
                user_id=user_id.value,
                invite_link_id=self.enlace,
                requires_approval=aprobar,
            )
        )

    async def inscripcion(self, torneo, user_id) -> Enrollment | None:
        async with self.uow:
            return await self.uow.enrollments.find_by_user_and_competition(user_id, torneo)

    async def guarda(self, inscripcion: Enrollment) -> None:
        async with self.uow:
            await self.uow.enrollments.add(inscripcion)


@pytest.fixture
def escena():
    return _Escena()


async def test_join_open_tournament_with_room_enrolls_approved_with_link(escena):
    """
    Given: un torneo abierto con sitio
    When: alguien entra con el enlace
    Then: queda APPROVED con el id del enlace, su cuenta bloqueada y Actividad avisada
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()

    respuesta = await escena.entrar(torneo, juan)

    inscripcion = await escena.inscripcion(torneo, juan)
    assert respuesta.already_in is False
    assert inscripcion.status is EnrollmentStatus.APPROVED
    assert inscripcion.joined_via_link_id == escena.enlace
    assert juan in escena.usuarios.bloqueadas
    escena.actividad.enrolled.assert_awaited_once()


async def test_join_when_already_approved_is_idempotent(escena):
    """
    Given: alguien ya inscrito y aprobado sin enlace
    When: entra con el enlace
    Then: `already_in`, su inscripción no cambia y no se avisa de nada
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await escena.guarda(
        Enrollment.direct_enroll(id=EnrollmentId.generate(), competition_id=torneo, user_id=juan)
    )

    respuesta = await escena.entrar(torneo, juan)

    assert respuesta.already_in is True
    assert (await escena.inscripcion(torneo, juan)).joined_via_link_id is None
    escena.actividad.enrolled.assert_not_awaited()


@pytest.mark.parametrize("factoria", [Enrollment.request, Enrollment.invite])
async def test_join_with_pending_enrollment_approves_it_with_link(escena, factoria):
    """
    Given: alguien con su solicitud (REQUESTED) o una inscripción INVITED
    When: entra con el enlace
    Then: esa misma queda aprobada y con el enlace
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    pendiente = factoria(id=EnrollmentId.generate(), competition_id=torneo, user_id=juan)
    await escena.guarda(pendiente)

    await escena.entrar(torneo, juan)

    inscripcion = await escena.inscripcion(torneo, juan)
    assert inscripcion.id == pendiente.id
    assert inscripcion.status is EnrollmentStatus.APPROVED
    assert inscripcion.joined_via_link_id == escena.enlace


async def test_join_with_pending_invitation_accepts_it(escena):
    """
    Given: alguien con una invitación pendiente a ese torneo (por su cuenta)
    When: entra con el enlace
    Then: la invitación queda aceptada y su aviso de invitado se retira
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=torneo,
        inviter_id=escena.creador,
        invitee_email="juan@test.com",
        invitee_user_id=juan,
    )
    async with escena.uow:
        await escena.uow.invitations.add(invitacion)

    await escena.entrar(torneo, juan)

    async with escena.uow:
        guardada = await escena.uow.invitations.find_by_id(invitacion.id)
    assert guardada.status is InvitationStatus.ACCEPTED
    escena.actividad.invitation_answered.assert_awaited_once()


async def test_join_after_withdrawing_reuses_enrollment_with_link(escena):
    """
    Given: alguien que se retiró del torneo
    When: vuelve con el enlace
    Then: se reutiliza su fila, aprobada y con el enlace
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    vieja = Enrollment.direct_enroll(
        id=EnrollmentId.generate(), competition_id=torneo, user_id=juan
    )
    vieja.withdraw()
    await escena.guarda(vieja)

    await escena.entrar(torneo, juan)

    inscripcion = await escena.inscripcion(torneo, juan)
    assert inscripcion.id == vieja.id
    assert inscripcion.status is EnrollmentStatus.APPROVED
    assert inscripcion.joined_via_link_id == escena.enlace


async def test_join_full_tournament_is_not_available_full(escena):
    """
    Given: un torneo de 2 plazas con el creador y otro dentro
    When: un tercero entra con el enlace
    Then: no disponible con motivo FULL, y no entra
    """
    torneo = await escena.torneo(max_players=2)
    await escena.entrar(torneo, escena.usuarios.alta())
    tercero = escena.usuarios.alta()

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, tercero)

    assert error.value.motivo is EstadoDeLaEntrada.FULL
    assert await escena.inscripcion(torneo, tercero) is None


async def test_join_closed_tournament_is_not_available_closed(escena):
    """
    Given: un torneo con las inscripciones cerradas
    When: alguien entra con el enlace
    Then: no disponible con motivo CLOSED
    """
    torneo = await escena.torneo()
    async with escena.uow:
        competicion = await escena.uow.competitions.find_by_id(torneo)
        competicion.close_enrollments()
        await escena.uow.competitions.update(competicion)

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, escena.usuarios.alta())

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED


async def test_join_without_gender_raises_gender_required(escena):
    """
    Given: alguien sin género en su perfil
    When: entra con el enlace
    Then: GenderRequiredError (la web se lo pide y reintenta), sin inscripción
    """
    torneo = await escena.torneo()
    sin_genero = escena.usuarios.alta(gender=None)

    with pytest.raises(GenderRequiredError):
        await escena.entrar(torneo, sin_genero)

    assert await escena.inscripcion(torneo, sin_genero) is None


async def test_join_stableford_without_handicap_raises_handicap_required(escena):
    """
    Given: un Stableford y alguien sin hándicap
    When: entra con el enlace
    Then: HandicapRequiredError
    """
    torneo = await escena.torneo(tipo="STABLEFORD")

    with pytest.raises(HandicapRequiredError):
        await escena.entrar(torneo, escena.usuarios.alta(handicap=None))


async def test_join_missing_tournament_raises_not_found(escena):
    """
    Given: un torneo que no existe
    When: alguien entra con el enlace
    Then: CompetitionNotFoundError
    """
    with pytest.raises(CompetitionNotFoundError):
        await escena.entrar(CompetitionId.generate(), escena.usuarios.alta())


@pytest.mark.parametrize("cierre", ["quitar_por_el_organizador", "rechazar_por_el_organizador"])
async def test_join_after_organizer_removed_or_rejected_is_closed(escena, cierre):
    """
    Given: alguien a quien el organizador quitó, o cuya solicitud rechazó
    When: vuelve con el enlace
    Then: no disponible: CLOSED, y su inscripción sigue cerrada
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    if cierre == "quitar_por_el_organizador":
        vieja = Enrollment.direct_enroll(
            id=EnrollmentId.generate(), competition_id=torneo, user_id=juan
        )
    else:
        vieja = Enrollment.request(id=EnrollmentId.generate(), competition_id=torneo, user_id=juan)
    getattr(vieja, cierre)()
    await escena.guarda(vieja)

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, juan)

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED
    assert (await escena.inscripcion(torneo, juan)).status is vieja.status


async def test_join_with_teams_formed_is_closed_and_keeps_teams(escena):
    """
    Given: un torneo abierto con los equipos ya formados (sin partidos)
    When: alguien entra con el enlace
    Then: CLOSED; los equipos no se deshacen (las invitaciones sí lo harían, B3)
    """
    torneo = await escena.torneo()
    async with escena.uow:
        await escena.uow.team_assignments.add(
            TeamAssignment.create(
                competition_id=torneo,
                team_a_player_ids=[escena.creador],
                team_b_player_ids=[escena.usuarios.alta()],
                mode=TeamAssignmentMode.MANUAL,
            )
        )

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, escena.usuarios.alta())

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED
    async with escena.uow:
        assert await escena.uow.team_assignments.find_by_competition(torneo) is not None


async def test_join_with_new_request_after_being_rejected_is_closed(escena):
    """
    Given: el organizador rechazó a Juan, y Juan ha vuelto a pedir plaza (REQUESTED)
    When: Juan entra con el enlace
    Then: CLOSED: su propia solicitud no le readmite, y sigue REQUESTED
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    solicitud = Enrollment.request(id=EnrollmentId.generate(), competition_id=torneo, user_id=juan)
    solicitud.rechazar_por_el_organizador()
    solicitud.volver_a_entrar(aprobada=False)
    await escena.guarda(solicitud)

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, juan)

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED
    assert (await escena.inscripcion(torneo, juan)).status is EnrollmentStatus.REQUESTED


async def test_join_and_card_with_draft_open_are_closed(escena):
    """
    Given: un torneo abierto con la sala del draft abierta
    When: alguien entra con el enlace, y se pide su ficha
    Then: los dos dicen CLOSED: una sola regla para la ficha y la entrada
    """
    from src.modules.competition.application.dto.invite_link_entry_dto import (
        GetCompetitionInviteCardRequestDTO,
    )
    from src.modules.competition.application.use_cases.get_competition_invite_card_use_case import (
        GetCompetitionInviteCardUseCase,
    )
    from src.modules.competition.domain.entities.draft import Draft

    torneo = await escena.torneo()
    async with escena.uow:
        await escena.uow.drafts.add(Draft.create(torneo, escena.creador, escena.usuarios.alta()))

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, escena.usuarios.alta())
    ficha = await GetCompetitionInviteCardUseCase(escena.uow, usuarios=escena.usuarios).execute(
        GetCompetitionInviteCardRequestDTO(competition_id=torneo.value)
    )

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED
    assert ficha.state is EstadoDeLaEntrada.CLOSED


async def _invitacion(escena, torneo, *, user_id=None, email="juan@test.com") -> Invitation:
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=torneo,
        inviter_id=escena.creador,
        invitee_email=email,
        invitee_user_id=user_id,
    )
    async with escena.uow:
        await escena.uow.invitations.add(invitacion)
    return invitacion


async def _retira(escena, invitacion) -> None:
    async with escena.uow:
        invitacion.cancel()
        await escena.uow.invitations.update(invitacion)


@pytest.mark.parametrize("verificado", [True, False])
async def test_join_after_invitation_withdrawn_is_closed(escena, verificado):
    """
    Given: el organizador retiró la invitación de Juan (a su correo, B2)
    When: Juan entra con el enlace
    Then: CLOSED si ese correo es el suyo verificado; si no lo ha verificado, el correo
          aún no es suyo (F-07) y entra
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    escena.usuarios.correos[juan] = ("juan@test.com", verificado)
    await _retira(escena, await _invitacion(escena, torneo))

    if verificado:
        with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
            await escena.entrar(torneo, juan)
        assert error.value.motivo is EstadoDeLaEntrada.CLOSED
    else:
        assert (await escena.entrar(torneo, juan)).already_in is False


async def test_join_after_withdrawn_then_invited_again_enters(escena):
    """
    Given: el organizador retiró la invitación de Juan (por su cuenta) y luego le invitó otra vez
    When: Juan entra con el enlace
    Then: entra: la invitación nueva le readmite (y queda aceptada)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await _retira(escena, await _invitacion(escena, torneo, user_id=juan))
    nueva = await _invitacion(escena, torneo, user_id=juan)

    respuesta = await escena.entrar(torneo, juan)

    assert respuesta.already_in is False
    async with escena.uow:
        assert (await escena.uow.invitations.find_by_id(nueva.id)).status is (
            InvitationStatus.ACCEPTED
        )


async def _aprobadas(escena, torneo) -> int:
    async with escena.uow:
        return await escena.uow.enrollments.count_approved(torneo)


async def test_join_with_approval_creates_a_request_with_the_link(escena):
    """
    Given: un torneo abierto y un enlace que pide aprobar cada entrada
    When: Juan entra con él
    Then: su solicitud REQUESTED con el enlace, sin ocupar plaza ni avisar como inscrito;
          el número del organizador se refresca (tiene una solicitud por aprobar) (R1)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    antes = await _aprobadas(escena, torneo)

    respuesta = await escena.entrar(torneo, juan, aprobar=True)

    inscripcion = await escena.inscripcion(torneo, juan)
    assert (respuesta.already_in, respuesta.pending_approval) == (False, True)
    assert inscripcion.status is EnrollmentStatus.REQUESTED
    assert inscripcion.joined_via_link_id == escena.enlace
    assert await _aprobadas(escena, torneo) == antes
    assert [a.user_id for a in escena.buzon.avisos] == [escena.creador]
    escena.actividad.enrolled.assert_not_awaited()


async def test_join_with_approval_twice_keeps_one_request(escena):
    """
    Given: Juan ya pidió entrar con el enlace
    When: lo pulsa otra vez
    Then: la misma solicitud, pendiente (no `already_in`: no está dentro); nada nuevo (R2)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await escena.entrar(torneo, juan, aprobar=True)
    primera = await escena.inscripcion(torneo, juan)
    escena.buzon.avisos.clear()

    respuesta = await escena.entrar(torneo, juan, aprobar=True)

    # `already_in` solo dice «dentro»: una solicitud no lo está
    assert (respuesta.already_in, respuesta.pending_approval) == (False, True)
    assert respuesta.repeated_request is True
    assert (await escena.inscripcion(torneo, juan)).id == primera.id
    assert escena.buzon.avisos == []


async def test_join_with_approval_full_or_without_gender_creates_nothing(escena):
    """
    Given: un torneo lleno; Eva, y Luis sin género
    When: entran con un enlace que pide aprobar
    Then: FULL a Eva; a Luis, antes, GenderRequiredError; ninguna solicitud (R3)
    """
    # El organizador juega: con él y uno más, lleno
    lleno = await escena.torneo(max_players=2)
    await escena.entrar(lleno, escena.usuarios.alta())
    luis, eva = escena.usuarios.alta(gender=None), escena.usuarios.alta()

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as lleno_error:
        await escena.entrar(lleno, eva, aprobar=True)
    with pytest.raises(GenderRequiredError):
        await escena.entrar(lleno, luis, aprobar=True)

    assert lleno_error.value.motivo is EstadoDeLaEntrada.FULL
    assert await escena.inscripcion(lleno, eva) is None
    assert await escena.inscripcion(lleno, luis) is None


async def test_join_with_approval_after_rejection_is_closed(escena):
    """
    Given: Juan pidió entrar con el enlace y el organizador le rechazó
    When: lo pulsa otra vez
    Then: CLOSED (R3)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await escena.entrar(torneo, juan, aprobar=True)
    solicitud = await escena.inscripcion(torneo, juan)
    solicitud.rechazar_por_el_organizador()
    async with escena.uow:
        await escena.uow.enrollments.update(solicitud)

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, juan, aprobar=True)

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED


async def test_join_with_approval_when_already_invited_enters_directly(escena):
    """
    Given: un enlace que pide aprobar; Juan con una inscripción INVITED, y Bea con una
           invitación pendiente
    When: entran con el enlace
    Then: los dos aprobados: ya les invitó el organizador (R4)
    """
    torneo = await escena.torneo()
    juan, bea = escena.usuarios.alta(), escena.usuarios.alta()
    await escena.guarda(
        Enrollment.invite(id=EnrollmentId.generate(), competition_id=torneo, user_id=juan)
    )
    async with escena.uow:
        await escena.uow.invitations.add(
            Invitation.create(
                id=InvitationId.generate(),
                competition_id=torneo,
                inviter_id=escena.creador,
                invitee_email="bea@test.com",
                invitee_user_id=bea,
            )
        )

    de_juan = await escena.entrar(torneo, juan, aprobar=True)
    de_bea = await escena.entrar(torneo, bea, aprobar=True)

    assert (de_juan.pending_approval, de_bea.pending_approval) == (False, False)
    assert (await escena.inscripcion(torneo, juan)).status is EnrollmentStatus.APPROVED
    assert (await escena.inscripcion(torneo, bea)).status is EnrollmentStatus.APPROVED


async def test_join_without_approval_approves_an_old_request(escena):
    """
    Given: Juan pidió entrar cuando el enlace pedía aprobar; el organizador lo apagó
    When: Juan pulsa el enlace otra vez
    Then: entra directo, como entra hoy quien tiene su solicitud (A2)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await escena.entrar(torneo, juan, aprobar=True)

    respuesta = await escena.entrar(torneo, juan)

    assert (respuesta.already_in, respuesta.pending_approval) == (False, False)
    assert (await escena.inscripcion(torneo, juan)).status is EnrollmentStatus.APPROVED


async def test_join_with_approval_and_pending_request_in_closed_tournament_is_closed(escena):
    """
    Given: Juan con su solicitud por el enlace; el torneo cierra sus inscripciones
    When: Juan pulsa el enlace otra vez
    Then: CLOSED: lo de la solicitud se dice después de las puertas (R5)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await escena.entrar(torneo, juan, aprobar=True)
    async with escena.uow:
        competicion = await escena.uow.competitions.find_by_id(torneo)
        competicion.close_enrollments()
        await escena.uow.competitions.update(competicion)

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, juan, aprobar=True)

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED


async def test_join_with_approval_and_invitation_to_verified_email_enters_directly(escena):
    """
    Given: un enlace que pide aprobar; una invitación pendiente al correo verificado de
           Eva, sin inscripción INVITED ni su cuenta en la invitación
    When: Eva entra con el enlace
    Then: aprobada directamente: el organizador ya la invitó (R4)
    """
    torneo = await escena.torneo()
    eva = escena.usuarios.alta()
    escena.usuarios.correos[eva] = ("eva@test.com", True)
    async with escena.uow:
        await escena.uow.invitations.add(
            Invitation.create(
                id=InvitationId.generate(),
                competition_id=torneo,
                inviter_id=escena.creador,
                invitee_email="eva@test.com",
            )
        )

    respuesta = await escena.entrar(torneo, eva, aprobar=True)

    assert respuesta.pending_approval is False
    assert (await escena.inscripcion(torneo, eva)).status is EnrollmentStatus.APPROVED


async def test_join_with_approval_tells_nobody_but_the_organisers_number(escena):
    """
    Given: un enlace que pide aprobar
    When: Juan pide entrar
    Then: solo el número del organizador: ni «inscrito», ni a sus amigos, nada en Actividad
          desde aquí (el aviso de la solicitud lo pone el enlace) (R1)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()

    await escena.entrar(torneo, juan, aprobar=True)

    assert escena.actividad.method_calls == []
    assert [(a.user_id, a.kind.value) for a in escena.buzon.avisos] == [(escena.creador, "BADGE")]


async def test_join_with_approval_in_a_public_tournament_enters_directly(escena):
    """
    Given: un enlace con la aprobación encendida de un torneo que es PÚBLICO
    When: Juan entra con él
    Then: entra directo: aprobar cada entrada solo vale en un privado (decisión del dueño)
    """
    torneo = await escena.torneo(visibility=Visibility.PUBLIC)
    juan = escena.usuarios.alta()

    respuesta = await escena.entrar(torneo, juan, aprobar=True)

    assert respuesta.pending_approval is False
    assert (await escena.inscripcion(torneo, juan)).status is EnrollmentStatus.APPROVED


async def test_join_with_approval_marks_an_old_request_with_the_link(escena):
    """
    Given: Juan con una solicitud de antes, sin enlace (pidió plaza por su cuenta)
    When: entra con el enlace que pide aprobar
    Then: la misma solicitud, ahora con el enlace: apagar la aprobación la incluye (R6)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await escena.guarda(
        Enrollment.request(id=EnrollmentId.generate(), competition_id=torneo, user_id=juan)
    )

    respuesta = await escena.entrar(torneo, juan, aprobar=True)

    inscripcion = await escena.inscripcion(torneo, juan)
    assert respuesta.repeated_request is True
    assert (inscripcion.status, inscripcion.joined_via_link_id) == (
        EnrollmentStatus.REQUESTED,
        escena.enlace,
    )


async def test_join_with_approval_twice_through_the_same_link_writes_nothing(escena, monkeypatch):
    """
    Given: Juan ya pidió entrar con el enlace
    When: lo pulsa otra vez con el mismo enlace
    Then: no se guarda nada: su solicitud no cambia (R7)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await escena.entrar(torneo, juan, aprobar=True)
    guardadas: list = []

    async def update(inscripcion):
        guardadas.append(inscripcion)

    monkeypatch.setattr(escena.uow.enrollments, "update", update)

    await escena.entrar(torneo, juan, aprobar=True)

    assert guardadas == []


async def test_join_removed_then_invited_again_enters_and_is_readmitted(escena):
    """
    Given: el organizador quitó a Juan y luego le volvió a invitar (invitación pendiente)
    When: Juan entra con el enlace
    Then: entra como cualquier invitado: aprobado, sin la marca de quitado, y su
          invitación aceptada (la invitación nueva manda; decisión del dueño)
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await escena.entrar(torneo, juan)
    quitada = await escena.inscripcion(torneo, juan)
    quitada.quitar_por_el_organizador()
    async with escena.uow:
        await escena.uow.enrollments.update(quitada)
    nueva = await _invitacion(escena, torneo, user_id=juan)

    respuesta = await escena.entrar(torneo, juan)

    inscripcion = await escena.inscripcion(torneo, juan)
    assert respuesta.already_in is False
    assert (inscripcion.status, inscripcion.removed_by_organizer) == (
        EnrollmentStatus.APPROVED,
        False,
    )
    async with escena.uow:
        assert (await escena.uow.invitations.find_by_id(nueva.id)).status is (
            InvitationStatus.ACCEPTED
        )


async def test_join_removed_and_not_invited_is_still_closed(escena):
    """Given Juan quitado sin invitación nueva / When entra con el enlace / Then CLOSED."""
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    await escena.entrar(torneo, juan)
    quitada = await escena.inscripcion(torneo, juan)
    quitada.quitar_por_el_organizador()
    async with escena.uow:
        await escena.uow.enrollments.update(quitada)

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, juan)

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED


@pytest.mark.parametrize("a_su_correo", [False, True])
async def test_join_removed_with_an_invitation_from_before_is_still_closed(escena, a_su_correo):
    """
    Given: Juan con una invitación pendiente (a su cuenta o a su correo verificado) que el
           organizador le mandó ANTES de quitarle
    When: Juan entra con el enlace
    Then: CLOSED: solo le readmite una invitación de después de quitarle
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    if a_su_correo:
        escena.usuarios.correos[juan] = ("juan@test.com", True)
    await escena.entrar(torneo, juan)
    await _invitacion(escena, torneo, user_id=None if a_su_correo else juan)
    quitada = await escena.inscripcion(torneo, juan)
    quitada.quitar_por_el_organizador()
    async with escena.uow:
        await escena.uow.enrollments.update(quitada)

    with pytest.raises(EntradaPorEnlaceNoDisponibleError) as error:
        await escena.entrar(torneo, juan)

    assert error.value.motivo is EstadoDeLaEntrada.CLOSED


async def test_join_removed_then_invited_to_verified_email_enters(escena):
    """
    Given: el organizador quitó a Juan y LUEGO le invitó a su correo verificado
    When: Juan entra con el enlace
    Then: entra, readmitido
    """
    torneo = await escena.torneo()
    juan = escena.usuarios.alta()
    escena.usuarios.correos[juan] = ("juan@test.com", True)
    await escena.entrar(torneo, juan)
    quitada = await escena.inscripcion(torneo, juan)
    quitada.quitar_por_el_organizador()
    async with escena.uow:
        await escena.uow.enrollments.update(quitada)
    await _invitacion(escena, torneo, user_id=None)

    await escena.entrar(torneo, juan)

    inscripcion = await escena.inscripcion(torneo, juan)
    assert (inscripcion.status, inscripcion.removed_by_organizer) == (
        EnrollmentStatus.APPROVED,
        False,
    )
