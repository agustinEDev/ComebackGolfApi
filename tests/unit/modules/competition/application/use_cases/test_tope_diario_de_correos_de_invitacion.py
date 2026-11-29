"""
El tope diario de correos de invitación por organizador (auditoría v2, V-01).

Mailgun y Resend dan unos 200 correos al día entre los dos, y son los únicos que
pueden mandar los de verificar la cuenta y restablecer la contraseña (Brevo reescribe
los enlaces). Sin tope diario, una cuenta invitando 100 por hora los gastaba en dos
horas. Pasado el tope, la invitación se crea igual (el invitado con cuenta la ve en la
app); solo no sale el correo.

| Caso | Invitaciones de ese organizador en las últimas 24 h | Esta invitación   | Correo   |
|------|-----------------------------------------------------|-------------------|----------|
| D1   | 49                                                  | se crea (la 50.ª) | sale     |
| D2   | 50                                                  | se crea (la 51.ª) | no sale  |
| D3   | 50, pero hace 25 h                                  | se crea           | sale     |
| D4   | 50 de OTRO organizador                              | se crea           | sale     |
| D5   | 50, invitando por id                                | se crea           | no sale  |
"""

from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

from src.modules.competition.application.dto.competition_dto import (
    CreateCompetitionRequestDTO,
)
from src.modules.competition.application.dto.invitation_dto import (
    SendInvitationByEmailRequestDTO,
    SendInvitationByUserIdRequestDTO,
)
from src.modules.competition.application.services.envio_de_invitaciones import (
    CORREOS_DE_INVITACION_POR_DIA,
)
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
from src.modules.competition.domain.services.location_builder import LocationBuilder
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as CompetitionInMemoryUoW,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as UserInMemoryUoW,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.gender import Gender
from tests.unit.modules.competition.application.use_cases.helpers import USUARIOS_CON_GENERO

pytestmark = pytest.mark.asyncio


async def test_el_tope_es_50_al_dia():
    assert CORREOS_DE_INVITACION_POR_DIA == 50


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


async def _montaje(previas: int, hace: timedelta, de_otro: bool = False):
    """Una competición de 200 plazas y `previas` invitaciones creadas `hace` tiempo."""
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
    competicion_id = CompetitionId(comp.id)
    cuando = ahora_utc_sin_zona() - hace
    async with comp_uow:
        for i in range(previas):
            await comp_uow.invitations.add(
                Invitation.reconstruct(
                    id=InvitationId.generate(),
                    competition_id=competicion_id,
                    inviter_id=otro.id if de_otro else creador.id,
                    invitee_email=f"previa{i}@test.com",
                    status=InvitationStatus.PENDING,
                    expires_at=ahora_utc_sin_zona() + timedelta(days=7),
                    created_at=cuando,
                    updated_at=cuando,
                )
            )
        await comp_uow.commit()
    correo = AsyncMock()
    correo.send_invitation_email = AsyncMock(return_value=True)
    return comp_uow, user_uow, creador, comp, correo


async def _invita_por_correo(comp_uow, user_uow, creador, comp, correo):
    return await SendInvitationByEmailUseCase(comp_uow, user_uow, email_service=correo).execute(
        SendInvitationByEmailRequestDTO(
            competition_id=comp.id,
            inviter_id=creador.id.value,
            invitee_email="nueva@test.com",
        )
    )


async def test_d1_la_50_aun_manda_el_correo():
    comp_uow, user_uow, creador, comp, correo = await _montaje(49, timedelta(hours=2))

    resultado = await _invita_por_correo(comp_uow, user_uow, creador, comp, correo)

    assert resultado.status == "PENDING"
    correo.send_invitation_email.assert_awaited_once()


async def test_d2_la_51_se_crea_pero_sin_correo():
    comp_uow, user_uow, creador, comp, correo = await _montaje(50, timedelta(hours=2))

    resultado = await _invita_por_correo(comp_uow, user_uow, creador, comp, correo)

    assert resultado.status == "PENDING"
    async with comp_uow:
        guardada = await comp_uow.invitations.find_by_id(InvitationId(resultado.id))
    assert guardada is not None
    correo.send_invitation_email.assert_not_awaited()


async def test_d3_las_de_hace_mas_de_un_dia_no_cuentan():
    comp_uow, user_uow, creador, comp, correo = await _montaje(50, timedelta(hours=25))

    await _invita_por_correo(comp_uow, user_uow, creador, comp, correo)

    correo.send_invitation_email.assert_awaited_once()


async def test_d4_el_tope_es_de_cada_organizador():
    comp_uow, user_uow, creador, comp, correo = await _montaje(50, timedelta(hours=2), de_otro=True)

    await _invita_por_correo(comp_uow, user_uow, creador, comp, correo)

    correo.send_invitation_email.assert_awaited_once()


async def test_d5_invitando_por_id_tambien_frena_el_correo():
    comp_uow, user_uow, creador, comp, correo = await _montaje(50, timedelta(hours=2))
    invitado = await _usuario(user_uow, "invitado@test.com", verificado=True)

    resultado = await SendInvitationByUserIdUseCase(
        comp_uow, user_uow, email_service=correo
    ).execute(
        SendInvitationByUserIdRequestDTO(
            competition_id=comp.id,
            inviter_id=creador.id.value,
            invitee_user_id=invitado.id.value,
        )
    )

    assert resultado.status == "PENDING"
    correo.send_invitation_email.assert_not_awaited()
