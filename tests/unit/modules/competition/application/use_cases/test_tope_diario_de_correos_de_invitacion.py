"""
El tope diario de correos de invitación por organizador (auditoría v2, V-01).

Mailgun y Resend dan unos 200 correos al día entre los dos, y son los únicos que
pueden mandar los de verificar la cuenta y restablecer la contraseña (Brevo reescribe
los enlaces). El tope cuenta los correos que salen, invitando y reabriendo, en un cupo
por organizador de 50 en 24 horas.

| Caso | Cupo de hoy del organizador | Invitado                 | Resultado                                  |
|------|-----------------------------|--------------------------|--------------------------------------------|
| D1   | 49 gastados                 | por correo, sin cuenta   | se crea y sale el correo (el 50.º)         |
| D2   | lleno                       | por correo, con cuenta   | se crea sin correo (le sale en la app)     |
| D3   | lleno                       | por correo, sin cuenta   | 429: no se crea (nunca se enteraría)       |
| D4   | lleno con los de hace 25 h  | por correo, sin cuenta   | se crea y sale el correo                   |
| D5   | lleno el de OTRO organizador| por correo, sin cuenta   | se crea y sale el correo                   |
| D6   | lleno                       | por id (con cuenta)      | se crea sin correo                         |
| D7   | 49 gastados                 | duplicada (409)          | no gasta: se rechaza antes de reservar     |
| D8   | 49 gastados                 | falla al guardarse       | el correo reservado vuelve al cupo         |
| D9   | dos reservas, falla la 1.ª  | (cupo directo)           | vuelve la 1.ª, no la última (CodeRabbit)   |
| R1   | lleno                       | reabrir, 2 sin cuenta    | no se reenvía ninguno                      |
| R2   | 49 gastados                 | reabrir, 2 sin cuenta    | se reenvía uno y el cupo queda lleno       |
"""

from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from src.config.cupo_de_correos_de_invitacion import CupoDeCorreosDeInvitacionEnMemoria
from src.modules.competition.application.dto.competition_dto import (
    CreateCompetitionRequestDTO,
)
from src.modules.competition.application.dto.invitation_dto import (
    SendInvitationByEmailRequestDTO,
    SendInvitationByUserIdRequestDTO,
)
from src.modules.competition.application.ports.cupo_de_correos_de_invitacion_port import (
    CORREOS_DE_INVITACION_POR_DIA,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.reapertura import Reapertura
from src.modules.competition.application.use_cases.create_competition_use_case import (
    CreateCompetitionUseCase,
)
from src.modules.competition.application.use_cases.send_invitation_by_email_use_case import (
    SendInvitationByEmailUseCase,
)
from src.modules.competition.application.use_cases.send_invitation_by_user_id_use_case import (
    SendInvitationByUserIdUseCase,
)
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.exceptions.competition_violations import (
    DuplicateInvitationViolation,
    InvitationEmailDailyLimitViolation,
)
from src.modules.competition.domain.services.location_builder import LocationBuilder
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as CompetitionInMemoryUoW,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as UserInMemoryUoW,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.gender import Gender
from tests.unit.modules.competition.application.use_cases.helpers import USUARIOS_CON_GENERO

pytestmark = pytest.mark.asyncio


class Reloj:
    """Un reloj que se puede mover."""

    def __init__(self) -> None:
        self.ahora = ahora_utc_sin_zona()

    def __call__(self) -> datetime:
        return self.ahora


async def test_el_tope_es_50_al_dia():
    assert CORREOS_DE_INVITACION_POR_DIA == 50


def _gasta(cupo, organizador, cuantos: int) -> None:
    for _ in range(cuantos):
        assert cupo.reserva(organizador) is not None


async def test_d9_se_devuelve_la_reserva_que_fallo_no_la_ultima():
    # CodeRabbit en BE #99: con dos reservas del mismo organizador en vuelo, devolver la
    # primera no puede quitar la segunda, que ya salió y tiene que seguir contando
    reloj = Reloj()
    inicio = reloj.ahora
    cupo = CupoDeCorreosDeInvitacionEnMemoria(reloj=reloj, por_dia=2)
    organizador = UserId.generate()
    primera = cupo.reserva(organizador)
    reloj.ahora = inicio + timedelta(hours=1)
    assert cupo.reserva(organizador) is not None  # la segunda, que sí sale

    cupo.devuelve(primera)

    reloj.ahora = inicio + timedelta(hours=2)
    assert cupo.reserva(organizador) is not None  # ocupa el hueco de la primera
    assert cupo.reserva(organizador) is None  # lleno: la segunda sigue contando
    # Pasadas 24 h desde la primera, pero no desde la segunda: sigue lleno
    reloj.ahora = inicio + timedelta(hours=24, minutes=1)
    assert cupo.reserva(organizador) is None


async def _usuario(user_uow, email, verificado=False):
    user = User.create(
        first_name=email.split("@")[0].capitalize(),
        last_name="Prueba",
        email_str=email,
        plain_password="SecureP@ssw0rd123",
        gender=Gender.MALE,
    )
    if verificado:
        user.confirm_email_ownership()
    async with user_uow:
        await user_uow.users.save(user)
    return user


async def _montaje():
    """Una competición de 200 plazas, su organizador y otro organizador."""
    comp_uow, user_uow = CompetitionInMemoryUoW(), UserInMemoryUoW()
    creador = await _usuario(user_uow, "creador@test.com")
    otro = await _usuario(user_uow, "otro@test.com")
    comp = await CreateCompetitionUseCase(
        comp_uow, LocationBuilder(comp_uow.countries), USUARIOS_CON_GENERO
    ).execute(
        CreateCompetitionRequestDTO(
            name="Liga de invierno",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 3),
            main_country="ES",
            play_mode="SCRATCH",
            max_players=200,
        ),
        creador.id,
    )
    correo = AsyncMock()
    correo.send_invitation_email = AsyncMock(return_value=True)
    return comp_uow, user_uow, creador, otro, comp, correo


async def _por_correo(comp_uow, user_uow, creador, comp, correo, cupo, a="nueva@test.com"):
    return await SendInvitationByEmailUseCase(
        comp_uow, user_uow, email_service=correo, cupo=cupo
    ).execute(
        SendInvitationByEmailRequestDTO(
            competition_id=comp.id, inviter_id=creador.id.value, invitee_email=a
        )
    )


async def test_d1_el_50_aun_sale():
    comp_uow, user_uow, creador, _, comp, correo = await _montaje()
    cupo = CupoDeCorreosDeInvitacionEnMemoria()
    _gasta(cupo, creador.id, 49)

    resultado = await _por_correo(comp_uow, user_uow, creador, comp, correo, cupo)

    assert resultado.status == "PENDING"
    correo.send_invitation_email.assert_awaited_once()
    assert cupo.reserva(creador.id) is None


async def test_d2_con_cuenta_se_crea_sin_correo():
    comp_uow, user_uow, creador, _, comp, correo = await _montaje()
    await _usuario(user_uow, "concuenta@test.com", verificado=True)
    cupo = CupoDeCorreosDeInvitacionEnMemoria()
    _gasta(cupo, creador.id, 50)

    resultado = await _por_correo(
        comp_uow, user_uow, creador, comp, correo, cupo, a="concuenta@test.com"
    )

    assert resultado.status == "PENDING"
    # Atada a su cuenta (al organizador no se le enseña hasta que responda): la verá
    async with comp_uow:
        guardada = await comp_uow.invitations.find_by_id(InvitationId(resultado.id))
    assert guardada.invitee_user_id is not None
    correo.send_invitation_email.assert_not_awaited()


async def test_d3_sin_cuenta_se_rechaza_y_no_se_guarda():
    comp_uow, user_uow, creador, _, comp, correo = await _montaje()
    cupo = CupoDeCorreosDeInvitacionEnMemoria()
    _gasta(cupo, creador.id, 50)

    with pytest.raises(InvitationEmailDailyLimitViolation) as fallo:
        await _por_correo(comp_uow, user_uow, creador, comp, correo, cupo)

    assert fallo.value.limit == 50
    async with comp_uow:
        pendientes = await comp_uow.invitations.count_by_competition(CompetitionId(comp.id))
    assert pendientes == 0
    correo.send_invitation_email.assert_not_awaited()


async def test_d4_los_de_hace_mas_de_un_dia_no_cuentan():
    comp_uow, user_uow, creador, _, comp, correo = await _montaje()
    reloj = Reloj()
    cupo = CupoDeCorreosDeInvitacionEnMemoria(reloj=reloj)
    reloj.ahora -= timedelta(hours=25)
    _gasta(cupo, creador.id, 50)
    reloj.ahora += timedelta(hours=25)

    await _por_correo(comp_uow, user_uow, creador, comp, correo, cupo)

    correo.send_invitation_email.assert_awaited_once()


async def test_d5_el_cupo_es_de_cada_organizador():
    comp_uow, user_uow, creador, otro, comp, correo = await _montaje()
    cupo = CupoDeCorreosDeInvitacionEnMemoria()
    _gasta(cupo, otro.id, 50)

    await _por_correo(comp_uow, user_uow, creador, comp, correo, cupo)

    correo.send_invitation_email.assert_awaited_once()


async def test_d6_por_id_se_crea_sin_correo():
    comp_uow, user_uow, creador, _, comp, correo = await _montaje()
    invitado = await _usuario(user_uow, "invitado@test.com", verificado=True)
    cupo = CupoDeCorreosDeInvitacionEnMemoria()
    _gasta(cupo, creador.id, 50)

    resultado = await SendInvitationByUserIdUseCase(
        comp_uow, user_uow, email_service=correo, cupo=cupo
    ).execute(
        SendInvitationByUserIdRequestDTO(
            competition_id=comp.id,
            inviter_id=creador.id.value,
            invitee_user_id=invitado.id.value,
        )
    )

    assert resultado.status == "PENDING"
    correo.send_invitation_email.assert_not_awaited()


async def test_d7_si_no_se_guarda_el_correo_vuelve_al_cupo():
    comp_uow, user_uow, creador, _, comp, correo = await _montaje()
    cupo = CupoDeCorreosDeInvitacionEnMemoria()
    await _por_correo(comp_uow, user_uow, creador, comp, correo, cupo, a="repetida@test.com")
    _gasta(cupo, creador.id, 48)  # 1 + 48 = 49

    with pytest.raises(DuplicateInvitationViolation):
        await _por_correo(comp_uow, user_uow, creador, comp, correo, cupo, a="repetida@test.com")

    # La duplicada no gastó: aún cabe el 50.º
    assert cupo.reserva(creador.id) is not None
    assert cupo.reserva(creador.id) is None


async def test_d8_si_falla_al_guardarse_el_correo_vuelve_al_cupo(monkeypatch):
    comp_uow, user_uow, creador, _, comp, correo = await _montaje()
    cupo = CupoDeCorreosDeInvitacionEnMemoria()
    _gasta(cupo, creador.id, 49)

    async def falla(_invitacion):
        raise RuntimeError("se cayó la base")

    monkeypatch.setattr(comp_uow.invitations, "add", falla)
    with pytest.raises(RuntimeError):
        await _por_correo(comp_uow, user_uow, creador, comp, correo, cupo)

    assert cupo.reserva(creador.id) is not None
    correo.send_invitation_email.assert_not_awaited()


async def _reabre(comp_uow, user_uow, creador, comp, correo, cupo):
    """Dos invitaciones sin cuenta que vuelven al reabrir; solo el reenvío."""
    competicion = None
    invitaciones = [
        Invitation.create(
            id=InvitationId.generate(),
            competition_id=CompetitionId(comp.id),
            inviter_id=creador.id,
            invitee_email=f"vuelve{i}@test.com",
        )
        for i in range(2)
    ]
    async with comp_uow:
        competicion = await comp_uow.competitions.find_by_id(CompetitionId(comp.id))
    reapertura = Reapertura(
        comp_uow,
        None,
        ahora_utc_sin_zona,
        AvisosDeActividad(None),
        correos=correo,
        user_uow=user_uow,
        cupo=cupo,
        usuarios=USUARIOS_CON_GENERO,
    )
    await reapertura._reenviar(competicion, invitaciones)


async def test_r1_al_reabrir_sin_cupo_no_se_reenvia():
    comp_uow, user_uow, creador, _, comp, correo = await _montaje()
    cupo = CupoDeCorreosDeInvitacionEnMemoria()
    _gasta(cupo, creador.id, 50)

    await _reabre(comp_uow, user_uow, creador, comp, correo, cupo)

    correo.send_invitation_email.assert_not_awaited()


async def test_r2_al_reabrir_se_gasta_del_mismo_cupo():
    comp_uow, user_uow, creador, _, comp, correo = await _montaje()
    cupo = CupoDeCorreosDeInvitacionEnMemoria()
    _gasta(cupo, creador.id, 49)

    await _reabre(comp_uow, user_uow, creador, comp, correo, cupo)

    assert correo.send_invitation_email.await_count == 1
    assert cupo.reserva(creador.id) is None
