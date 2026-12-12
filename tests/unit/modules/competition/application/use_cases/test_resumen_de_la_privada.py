"""
El resumen público de un privado, según quién lo pida (11 dic 2026; ADR-066).

| Caso | Quien lo pide                                        | Le sale  |
|------|------------------------------------------------------|----------|
| U1   | un admin; uno con una invitación viva                | entero   |
| U2   | uno de fuera, con la llave (un amigo con evento)     | entero   |
| U3   | uno de fuera sin llave; sin puerto de llave; nadie   | lo mínimo|
"""

from uuid import UUID

import pytest

from src.modules.competition.application.dto.competition_dto import (
    GetCompetitionSummaryRequestDTO,
)
from src.modules.competition.application.use_cases.get_competition_summary_use_case import (
    GetCompetitionSummaryUseCase,
)
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.competition.application.services.test_quien_ve_la_privada import (
    ORGANIZADOR,
    YO,
    _torneo,
)

pytestmark = pytest.mark.asyncio


class _Eventos:
    def __init__(self, amigos=frozenset()):
        self.amigos = amigos
        self.pedidas = []

    async def amigos_con_evento_en(self, quien, competition_id):
        self.pedidas.append((quien, competition_id))
        return self.amigos


def _entero(resumen) -> bool:
    return None not in (resumen.id, resumen.name, resumen.start_date, resumen.end_date)


def _minimo(resumen) -> bool:
    return (resumen.id, resumen.name, resumen.start_date, resumen.end_date) == (None,) * 4


async def _pide(uow, competicion, eventos=None, **kwargs):
    return await GetCompetitionSummaryUseCase(uow, eventos).execute(
        GetCompetitionSummaryRequestDTO(competition_id=competicion.id.value, **kwargs)
    )


async def test_an_admin_and_an_invitee_get_it_all():
    """U1. Given un privado / When lo piden un admin y uno con invitación viva / Then entero."""
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    async with uow:
        await uow.invitations.add(
            Invitation.create(
                id=InvitationId.generate(),
                competition_id=competicion.id,
                inviter_id=ORGANIZADOR,
                invitee_email="yo@test.com",
                invitee_user_id=YO,
            )
        )
    otro = UUID("7d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6")

    de_admin = await _pide(uow, competicion, viewer_id=otro, is_admin=True)
    de_invitado = await _pide(uow, competicion, viewer_id=YO.value)

    assert _entero(de_admin) and _entero(de_invitado)
    assert de_invitado.name == str(competicion.name)
    assert de_invitado.start_date == competicion.dates.start_date
    assert de_invitado.end_date == competicion.dates.end_date
    assert de_invitado.id == competicion.id.value


async def test_an_outsider_with_the_key_gets_it_all():
    """U2. Given uno de fuera con un amigo con evento / Then entero, preguntando por ese torneo."""
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    eventos = _Eventos(frozenset({ORGANIZADOR}))

    resumen = await _pide(uow, competicion, eventos, viewer_id=YO.value)

    assert _entero(resumen)
    assert eventos.pedidas == [(YO, competicion.id)]


async def test_without_the_key_only_the_minimum():
    """U3. Given uno de fuera sin llave, sin puerto, o sin sesión / Then lo mínimo."""
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    sin_sesion = _Eventos(frozenset({ORGANIZADOR}))

    sin_llave = await _pide(uow, competicion, _Eventos(), viewer_id=YO.value)
    sin_puerto = await _pide(uow, competicion, viewer_id=YO.value)
    visitante = await _pide(uow, competicion, sin_sesion)

    assert _minimo(sin_llave) and _minimo(sin_puerto) and _minimo(visitante)
    assert sin_sesion.pedidas == []
    assert (visitante.visibility, visitante.status) == ("PRIVATE", competicion.status.value)
    assert visitante.tournament_type == competicion.tournament_type.value
    assert visitante.has_teams is competicion.tournament_type.has_teams


async def test_an_invitation_to_the_verified_email_gets_it_all():
    """U1. Given una invitación a su correo verificado / When lo pide con él / Then entero."""
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    async with uow:
        await uow.invitations.add(
            Invitation.create(
                id=InvitationId.generate(),
                competition_id=competicion.id,
                inviter_id=ORGANIZADOR,
                invitee_email="yo@test.com",
            )
        )

    con_correo = await _pide(uow, competicion, viewer_id=YO.value, viewer_email="yo@test.com")
    sin_correo = await _pide(uow, competicion, viewer_id=YO.value)

    assert _entero(con_correo) and _minimo(sin_correo)


async def test_a_pending_request_gets_name_and_dates_like_its_card():
    """U4. Given su solicitud pendiente (REQUESTED) / Then entero, como su tarjeta reducida."""
    from src.modules.competition.domain.entities.enrollment import Enrollment
    from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId

    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    async with uow:
        await uow.enrollments.add(Enrollment.request(EnrollmentId.generate(), competicion.id, YO))

    assert _entero(await _pide(uow, competicion, viewer_id=YO.value))
