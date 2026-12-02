"""
Lo que se guarda en competición con una cuenta dentro la exige activa y sin anonimizar, y
la bloquea en su transacción (2 dic 2026, ADR-059): así no se cuela nada tras borrarla.

| Caso | Situación                                         | Resultado                               |
|------|---------------------------------------------------|-----------------------------------------|
| K1   | crear una competición con la cuenta ya borrada    | AccountNoLongerActiveError (401), nada  |
| K2   | pedir plaza con la cuenta ya borrada              | AccountNoLongerActiveError, sin plaza   |
| K3   | aceptar una invitación con la cuenta ya borrada   | AccountNoLongerActiveError, sin plaza   |
| K4   | invitar por id a una cuenta borrada o desactivada | InviteeNotFoundError (404), sin invitar |
| K5   | invitar por id con la cuenta de quien invita borrada | AccountNoLongerActiveError           |
| K6   | con todo activo                                   | se bloquean las cuentas y se guarda     |
"""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from src.modules.competition.application.dto.competition_dto import CreateCompetitionRequestDTO
from src.modules.competition.application.dto.enrollment_dto import RequestEnrollmentRequestDTO
from src.modules.competition.application.dto.invitation_dto import (
    RespondInvitationRequestDTO,
    SendInvitationByEmailRequestDTO,
    SendInvitationByUserIdRequestDTO,
)
from src.modules.competition.application.exceptions import InviteeNotFoundError
from src.modules.competition.application.use_cases.create_competition_use_case import (
    CreateCompetitionUseCase,
)
from src.modules.competition.application.use_cases.request_enrollment_use_case import (
    RequestEnrollmentUseCase,
)
from src.modules.competition.application.use_cases.respond_to_invitation_use_case import (
    RespondToInvitationUseCase,
)
from src.modules.competition.application.use_cases.send_invitation_by_email_use_case import (
    SendInvitationByEmailUseCase,
)
from src.modules.competition.application.use_cases.send_invitation_by_user_id_use_case import (
    SendInvitationByUserIdUseCase,
)
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.services.location_builder import LocationBuilder
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as CompetitionInMemoryUoW,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import AccountNoLongerActiveError
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as UserInMemoryUoW,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.gender import Gender
from tests.unit.modules.competition.application.use_cases.test_request_enrollment_refusals import (
    _hoy,
    _publica,
)

pytestmark = pytest.mark.asyncio


class _Escenario:
    def __init__(self) -> None:
        self.comp = CompetitionInMemoryUoW()
        self.users = UserInMemoryUoW()

    async def cuenta(self, nombre: str, como: str = "activa") -> User:
        user = User.create(
            first_name=nombre,
            last_name="Prueba",
            email_str=f"{nombre.lower()}@test.com",
            plain_password="Secure!Pw2026x",
            gender=Gender.MALE,
        )
        if como == "anonimizada":
            user.anonimiza(ahora_utc_sin_zona())
        elif como == "desactivada":
            user.deactivate()
        async with self.users:
            await self.users.users.save(user)
        return user

    async def borra(self, user: User) -> None:
        async with self.users:
            guardada = await self.users.users.find_by_id(user.id)
            guardada.anonimiza(ahora_utc_sin_zona())
            await self.users.users.save(guardada)

    async def competicion(self, creador: User):
        return await CreateCompetitionUseCase(
            self.comp, LocationBuilder(self.comp.countries), self.users.users
        ).execute(
            CreateCompetitionRequestDTO(
                name="Copa",
                start_date=_hoy() + timedelta(days=30),
                end_date=_hoy() + timedelta(days=31),
                main_country="ES",
                play_mode="SCRATCH",
                max_players=24,
            ),
            creador.id,
        )

    def espia_el_bloqueo(self) -> AsyncMock:
        espia = AsyncMock(side_effect=self.users.users.lock_active)
        self.users.users.lock_active = espia
        return espia


# --- K1 ---------------------------------------------------------------------------------


async def test_crear_una_competicion_con_la_cuenta_borrada_da_401_y_no_guarda_nada():
    """
    Given: La cuenta de quien crea, ya anonimizada (el borrado ganó la carrera)
    When: Crea una competición
    Then: AccountNoLongerActiveError y no queda ninguna competición
    """
    e = _Escenario()
    creador = await e.cuenta("Ana", "anonimizada")

    with pytest.raises(AccountNoLongerActiveError):
        await e.competicion(creador)

    async with e.comp:
        assert await e.comp.competitions.find_all() == []


async def test_crear_una_competicion_bloquea_la_cuenta_de_quien_crea():
    """
    Given: Una cuenta activa
    When: Crea una competición
    Then: Su cuenta se bloquea en la transacción, y se crea
    """
    e = _Escenario()
    creador = await e.cuenta("Ana")
    espia = e.espia_el_bloqueo()

    creada = await e.competicion(creador)

    assert creada.id
    espia.assert_any_await(creador.id)


# --- K2 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("como", ["anonimizada", "desactivada"])
async def test_pedir_plaza_con_la_cuenta_borrada_da_401_sin_plaza(como):
    """
    Given: Una competición pública abierta y quien pide, anonimizada o desactivada
    When: Pide plaza
    Then: AccountNoLongerActiveError y ninguna inscripción
    """
    e = _Escenario()
    competicion = await _publica(e.comp, empieza=_hoy() + timedelta(days=3))
    quien = await e.cuenta("Luis", como)

    with pytest.raises(AccountNoLongerActiveError):
        await RequestEnrollmentUseCase(e.comp, e.users.users).execute(
            RequestEnrollmentRequestDTO(
                tee_color="YELLOW", competition_id=competicion.id.value, user_id=quien.id.value
            )
        )

    async with e.comp:
        assert await e.comp.enrollments.find_by_competition(competicion.id) == []


async def test_pedir_plaza_con_la_cuenta_activa_la_bloquea_y_entra():
    """
    Given: Una competición pública abierta y una cuenta activa
    When: Pide plaza
    Then: Su cuenta se bloquea y entra
    """
    e = _Escenario()
    competicion = await _publica(e.comp, empieza=_hoy() + timedelta(days=3))
    quien = await e.cuenta("Luis")
    espia = e.espia_el_bloqueo()

    respuesta = await RequestEnrollmentUseCase(e.comp, e.users.users).execute(
        RequestEnrollmentRequestDTO(
            tee_color="YELLOW", competition_id=competicion.id.value, user_id=quien.id.value
        )
    )

    assert respuesta.status in ("APPROVED", "REQUESTED")
    espia.assert_any_await(quien.id)


# --- K3 ---------------------------------------------------------------------------------


async def test_aceptar_una_invitacion_con_la_cuenta_borrada_da_401_sin_plaza():
    """
    Given: Una invitación a Luis, y su cuenta anonimizada antes de aceptarla
    When: Luis (una sesión vieja) la acepta
    Then: AccountNoLongerActiveError y ninguna inscripción suya
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana"), await e.cuenta("Luis")
    creada = await e.competicion(ana)
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=CompetitionId(creada.id),
        inviter_id=ana.id,
        invitee_email="luis@test.com",
        invitee_user_id=luis.id,
    )
    async with e.comp:
        await e.comp.invitations.add(invitacion)
    await e.borra(luis)

    with pytest.raises(AccountNoLongerActiveError):
        await RespondToInvitationUseCase(e.comp, e.users).execute(
            RespondInvitationRequestDTO(
                invitation_id=invitacion.id.value, user_id=luis.id.value, action="ACCEPT"
            )
        )

    async with e.comp:
        assert (
            await e.comp.enrollments.find_by_user_and_competition(luis.id, CompetitionId(creada.id))
            is None
        )


# --- K4 / K5 / K6 -----------------------------------------------------------------------


@pytest.mark.parametrize("como", ["anonimizada", "desactivada"])
async def test_invitar_por_id_a_una_cuenta_inactiva_da_no_encontrada(como):
    """
    Given: Una cuenta anonimizada o desactivada por el administrador
    When: El organizador la invita por su id
    Then: InviteeNotFoundError (404, como una que no existe) y ninguna invitación
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis", como)
    creada = await e.competicion(ana)

    with pytest.raises(InviteeNotFoundError):
        await SendInvitationByUserIdUseCase(e.comp, e.users).execute(
            SendInvitationByUserIdRequestDTO(
                competition_id=creada.id, inviter_id=ana.id.value, invitee_user_id=luis.id.value
            )
        )

    async with e.comp:
        assert await e.comp.invitations.find_by_competition(CompetitionId(creada.id)) == []


async def test_invitar_con_la_cuenta_de_quien_invita_borrada_da_401():
    """
    Given: Un organizador cuya cuenta se ha desactivado tras crear la competición
    When: Invita a una cuenta activa por su id
    Then: AccountNoLongerActiveError
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana"), await e.cuenta("Luis")
    creada = await e.competicion(ana)
    async with e.users:
        guardada = await e.users.users.find_by_id(ana.id)
        guardada.deactivate()

    with pytest.raises(AccountNoLongerActiveError):
        await SendInvitationByUserIdUseCase(e.comp, e.users).execute(
            SendInvitationByUserIdRequestDTO(
                competition_id=creada.id, inviter_id=ana.id.value, invitee_user_id=luis.id.value
            )
        )


async def test_invitar_por_id_con_todo_activo_bloquea_las_dos_cuentas():
    """
    Given: Organizador e invitado activos
    When: Invita por id
    Then: Se bloquean las dos cuentas y la invitación queda pendiente
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana"), await e.cuenta("Luis")
    creada = await e.competicion(ana)
    espia = e.espia_el_bloqueo()

    resultado = await SendInvitationByUserIdUseCase(e.comp, e.users).execute(
        SendInvitationByUserIdRequestDTO(
            competition_id=creada.id, inviter_id=ana.id.value, invitee_user_id=luis.id.value
        )
    )

    assert resultado.status == "PENDING"
    espia.assert_any_await(ana.id)
    espia.assert_any_await(luis.id)


# --- Orden de los bloqueos (revisión del 2 dic 2026) ------------------------------------
# El borrado bloquea la cuenta (FOR UPDATE) y luego borra sus invitaciones: aceptar tiene
# que bloquear la cuenta antes que la competición y la invitación, o se esperan en cruz


async def test_aceptar_bloquea_la_cuenta_antes_que_la_competicion_y_la_invitacion():
    """
    Given: Una invitación pendiente a una cuenta activa
    When: La acepta
    Then: En la transacción que guarda la plaza, su cuenta se bloquea antes que la
          competición y que la invitación, y entra. (La primera fase, que solo cierra una
          caducada, bloquea esas dos filas en su propia transacción, ya confirmada, y no
          espera nunca a una cuenta: no puede cruzarse con el borrado)
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana"), await e.cuenta("Luis")
    creada = await e.competicion(ana)
    invitacion = Invitation.create(
        id=InvitationId.generate(),
        competition_id=CompetitionId(creada.id),
        inviter_id=ana.id,
        invitee_email="luis@test.com",
        invitee_user_id=luis.id,
    )
    async with e.comp:
        await e.comp.invitations.add(invitacion)
    orden: list[str] = []
    for repo, metodo, nombre in (
        (e.users.users, "lock_active", "cuenta"),
        (e.comp.competitions, "find_by_id_for_update", "competicion"),
        (e.comp.invitations, "find_by_id_for_update", "invitacion"),
    ):
        original = getattr(repo, metodo)

        async def espia(*args, _original=original, _nombre=nombre, **kwargs):
            orden.append(_nombre)
            return await _original(*args, **kwargs)

        setattr(repo, metodo, AsyncMock(side_effect=espia))
    # El final de cada transacción de competición (confirmada o deshecha), para separar
    # los bloqueos de la primera fase de los de la que guarda la plaza
    for fin in ("commit", "rollback"):
        original_fin = getattr(e.comp, fin)

        async def termina(_original=original_fin):
            orden.append("|")
            await _original()

        setattr(e.comp, fin, termina)

    respuesta = await RespondToInvitationUseCase(e.comp, e.users).execute(
        RespondInvitationRequestDTO(
            invitation_id=invitacion.id.value, user_id=luis.id.value, action="ACCEPT"
        )
    )

    assert respuesta.status == "ACCEPTED"
    transacciones = [t.split(",") for t in ",".join(orden).split("|")]
    [la_de_la_plaza] = [t for t in transacciones if "cuenta" in t]
    cuenta = la_de_la_plaza.index("cuenta")
    assert "competicion" in la_de_la_plaza and "invitacion" in la_de_la_plaza
    assert cuenta < la_de_la_plaza.index("competicion")
    assert cuenta < la_de_la_plaza.index("invitacion")


# --- Invitar por correo -----------------------------------------------------------------


async def _por_correo(e: _Escenario, creada, quien: User, correo: str):
    return await SendInvitationByEmailUseCase(e.comp, e.users).execute(
        SendInvitationByEmailRequestDTO(
            competition_id=creada.id, inviter_id=quien.id.value, invitee_email=correo
        )
    )


@pytest.mark.parametrize("como", ["desactivada", "anonimizada"])
async def test_invitar_por_correo_a_una_cuenta_inactiva_da_no_encontrada(como):
    """
    Given: El correo de una cuenta desactivada, o el que ocupa el sitio del suyo en una
           borrada (anonimizada)
    When: El organizador invita a ese correo
    Then: InviteeNotFoundError (404) y ninguna invitación: nunca se guarda una invitación
          atada al id o al correo de una cuenta que ya no se puede usar
    """
    e = _Escenario()
    ana = await e.cuenta("Ana")
    luis = await e.cuenta("Luis", como)
    creada = await e.competicion(ana)

    with pytest.raises(InviteeNotFoundError):
        await _por_correo(e, creada, ana, str(luis.email))

    async with e.comp:
        assert await e.comp.invitations.find_by_competition(CompetitionId(creada.id)) == []


async def test_invitar_por_correo_con_la_cuenta_propia_inactiva_da_401():
    """Given: quien invita, desactivada a mitad / When: invita por correo / Then: 401."""
    e = _Escenario()
    ana = await e.cuenta("Ana")
    creada = await e.competicion(ana)
    async with e.users:
        (await e.users.users.find_by_id(ana.id)).deactivate()

    with pytest.raises(AccountNoLongerActiveError):
        await _por_correo(e, creada, ana, "nadie@test.com")


async def test_invitar_por_correo_bloquea_las_dos_cuentas_sin_cerrar_la_transaccion():
    """
    Given: Organizador activo y una cuenta activa con ese correo
    When: Invita a ese correo
    Then: Se bloquean las dos cuentas, sin entrar en la unidad de trabajo de usuarios
          (comparte la sesión: salir de ella confirmaría a mitad y soltaría los bloqueos),
          y la invitación queda pendiente
    """
    e = _Escenario()
    ana, luis = await e.cuenta("Ana"), await e.cuenta("Luis")
    creada = await e.competicion(ana)
    espia = e.espia_el_bloqueo()
    confirmaciones: list[bool] = []
    original = e.users.commit

    async def confirma():
        # Si se confirma con la invitación aún sin guardar, es la de en medio
        async with e.comp:
            hay = await e.comp.invitations.find_by_competition(CompetitionId(creada.id))
        confirmaciones.append(bool(hay))
        await original()

    e.users.commit = confirma

    resultado = await _por_correo(e, creada, ana, "luis@test.com")

    assert resultado.status == "PENDING"
    espia.assert_any_await(ana.id)
    espia.assert_any_await(luis.id)
    assert False not in confirmaciones


async def test_invitar_por_correo_a_uno_sin_cuenta_sigue_valiendo():
    """Given: un correo sin cuenta / When: se invita / Then: pendiente, como siempre."""
    e = _Escenario()
    ana = await e.cuenta("Ana")
    creada = await e.competicion(ana)

    resultado = await _por_correo(e, creada, ana, "nadie@test.com")

    assert resultado.status == "PENDING"
