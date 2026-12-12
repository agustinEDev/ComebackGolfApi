"""
Quién ve un torneo privado por su id (decisión del dueño, 11 dic 2026; ADR-066).

| Caso | Quien mira                                                  | Lo ve |
|------|-------------------------------------------------------------|-------|
| V1   | cualquiera, en uno público                                  | sí    |
| V2   | el organizador; un admin                                    | sí    |
| V3   | con su inscripción aprobada o invitada                      | sí    |
| V3b  | con solo su solicitud pendiente (REQUESTED)                 | no    |
| V4   | con una invitación pendiente a su cuenta o a su correo      | sí    |
| V5   | quitado, rechazado, retirado o cancelado; sin nada          | no    |
| V6   | con la invitación a un correo sin verificar (no es el suyo) | no    |
| V10  | quitado o rechazado, con una invitación de antes            | no    |
| V10b | quitado o rechazado, con una invitación de después          | sí    |
"""

from datetime import date
from uuid import uuid4

import pytest

from src.modules.competition.application.services.quien_ve_la_privada import la_ve
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_name import CompetitionName
from src.modules.competition.domain.value_objects.date_range import DateRange
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.invitacion_pendiente import (
    InvitacionPendiente,
)
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.location import Location
from src.modules.competition.domain.value_objects.visibility import Visibility
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.play_mode import PlayMode

pytestmark = pytest.mark.asyncio

ORGANIZADOR, YO = UserId.generate(), UserId.generate()


async def _torneo(uow, visibilidad=Visibility.PRIVATE) -> Competition:
    competicion = Competition.create(
        id=CompetitionId(uuid4()),
        creator_id=ORGANIZADOR,
        name=CompetitionName(f"Copa {uuid4().hex[:6]}"),
        dates=DateRange(start_date=date(2030, 6, 1), end_date=date(2030, 6, 3)),
        location=Location(main_country=CountryCode("ES")),
        play_mode=PlayMode.SCRATCH,
        team_1_name="A",
        team_2_name="B",
        visibility=visibilidad,
    )
    async with uow:
        await uow.competitions.add(competicion)
    return competicion


async def _con(uow, competicion, estado: str) -> None:
    if estado == "INVITED":
        inscripcion = Enrollment.invite(EnrollmentId.generate(), competicion.id, YO)
    else:
        inscripcion = Enrollment.request(EnrollmentId.generate(), competicion.id, YO)
        if estado == "APPROVED":
            inscripcion.approve()
        elif estado == "REJECTED":
            inscripcion.rechazar_por_el_organizador()
        elif estado == "CANCELLED":
            inscripcion.cancel()
        elif estado in ("WITHDRAWN", "QUITADO"):
            inscripcion.approve()
            if estado == "WITHDRAWN":
                inscripcion.withdraw()
            else:
                inscripcion.quitar_por_el_organizador()
    async with uow:
        await uow.enrollments.add(inscripcion)


async def _ve(uow, competicion, quien=YO, **kwargs) -> bool:
    async with uow:
        return await la_ve(uow, competicion, quien, **kwargs)


async def test_public_is_seen_by_anyone():
    """V1. Given uno público / When lo mira cualquiera / Then lo ve."""
    uow = InMemoryUnitOfWork()
    assert await _ve(uow, await _torneo(uow, Visibility.PUBLIC)) is True


async def test_private_is_seen_by_its_organiser_and_an_admin():
    """V2. Given uno privado / When lo miran su organizador y un admin / Then lo ven."""
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)

    assert await _ve(uow, competicion, ORGANIZADOR) is True
    assert await _ve(uow, competicion, es_admin=True) is True


@pytest.mark.parametrize("estado", ["APPROVED", "INVITED"])
async def test_private_is_seen_with_an_active_enrolment(estado):
    """V3. Given su inscripción aprobada o invitada / When lo mira / Then lo ve."""
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    await _con(uow, competicion, estado)

    assert await _ve(uow, competicion) is True


@pytest.mark.parametrize("a_su_correo", [False, True])
async def test_private_is_seen_with_a_pending_invitation(a_su_correo):
    """V4. Given una invitación pendiente a su cuenta o a su correo verificado / Then lo ve."""
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    async with uow:
        await uow.invitations.add(
            Invitation.create(
                id=InvitationId.generate(),
                competition_id=competicion.id,
                inviter_id=ORGANIZADOR,
                invitee_email="yo@test.com",
                invitee_user_id=None if a_su_correo else YO,
            )
        )

    assert await _ve(uow, competicion, email="yo@test.com" if a_su_correo else None) is True


@pytest.mark.parametrize(
    "estado", ["REQUESTED", "REJECTED", "CANCELLED", "WITHDRAWN", "QUITADO", None]
)
async def test_private_is_not_seen_without_an_active_enrolment(estado):
    """
    V3b, V5. Given solo su solicitud pendiente (ve lo del enlace y su «Solicitud enviada»),
             quitado, rechazado, retirado, cancelado o sin nada / Then no lo ve
    """
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    if estado is not None:
        await _con(uow, competicion, estado)

    assert await _ve(uow, competicion) is False


async def test_private_is_not_seen_with_an_invitation_to_an_unverified_email():
    """V6. Given una invitación a un correo que no ha verificado (sin correo) / Then no."""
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

    assert await _ve(uow, competicion, email=None) is False


async def test_what_the_caller_already_read_is_not_read_again():
    """
    V7. Given su inscripción ya leída (INVITED) o su invitación pendiente ya leída
    When: se aplica la regla con eso
    Then: lo ve sin volver a leer su inscripción ni sus invitaciones
    """
    from unittest.mock import AsyncMock

    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    uow.enrollments.find_by_user_and_competition = AsyncMock(side_effect=AssertionError)
    uow.invitations.competiciones_con_invitacion_pendiente = AsyncMock(side_effect=AssertionError)

    async with uow:
        invitada = await la_ve(
            uow,
            competicion,
            YO,
            su_inscripcion=Enrollment.invite(EnrollmentId.generate(), competicion.id, YO),
            inscripcion_leida=True,
        )
        con_invitacion = await la_ve(
            uow,
            competicion,
            YO,
            inscripcion_leida=True,
            invitacion=InvitacionPendiente(InvitationId.generate(), None, None),
        )

    assert (invitada, con_invitacion) == (True, True)


async def test_the_invitation_is_asked_for_that_tournament_only():
    """
    V8. Given una invitación pendiente a su cuenta en el privado
    When: se aplica la regla
    Then: lo ve preguntando por la de ese torneo, sin traer las de todos los suyos
    """
    from unittest.mock import AsyncMock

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
    uow.invitations.competiciones_con_invitacion_pendiente = AsyncMock(side_effect=AssertionError)

    assert await _ve(uow, competicion) is True


async def test_an_invitation_to_another_tournament_does_not_open_this_one():
    """V9. Given su invitación pendiente a otro privado / When mira este / Then no lo ve."""
    uow = InMemoryUnitOfWork()
    competicion, otra = await _torneo(uow), await _torneo(uow)
    async with uow:
        await uow.invitations.add(
            Invitation.create(
                id=InvitationId.generate(),
                competition_id=otra.id,
                inviter_id=ORGANIZADOR,
                invitee_email="yo@test.com",
                invitee_user_id=YO,
            )
        )

    assert (await _ve(uow, competicion), await _ve(uow, otra)) == (False, True)


def _invitacion(competicion) -> Invitation:
    return Invitation.create(
        id=InvitationId.generate(),
        competition_id=competicion.id,
        inviter_id=ORGANIZADOR,
        invitee_email="yo@test.com",
        invitee_user_id=YO,
    )


@pytest.mark.parametrize("estado", ["QUITADO", "REJECTED"])
async def test_an_invitation_from_before_the_removal_does_not_open_it(estado):
    """
    V10. Given una invitación viva suya y, después, el organizador le quita o rechaza
    When: lo mira, con la invitación leída o sin leer
    Then: no lo ve: esa invitación ya la tenía cuando le quitó
    """
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    invitacion = _invitacion(competicion)
    async with uow:
        await uow.invitations.add(invitacion)
    await _con(uow, competicion, estado)
    async with uow:
        suya = await uow.enrollments.find_by_user_and_competition(YO, competicion.id)
    leida = InvitacionPendiente(invitacion.id, invitacion.expires_at, invitacion.created_at)

    assert await _ve(uow, competicion) is False
    assert await _ve(uow, competicion, su_inscripcion=suya, inscripcion_leida=True) is False
    assert (
        await _ve(uow, competicion, su_inscripcion=suya, inscripcion_leida=True, invitacion=leida)
        is False
    )


@pytest.mark.parametrize("estado", ["QUITADO", "REJECTED"])
async def test_an_invitation_from_after_the_removal_opens_it(estado):
    """
    V10b. Given quitado o rechazado y, después, una invitación nueva del organizador
    When: lo mira, con la invitación leída o sin leer
    Then: lo ve
    """
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    await _con(uow, competicion, estado)
    invitacion = _invitacion(competicion)
    async with uow:
        await uow.invitations.add(invitacion)
        suya = await uow.enrollments.find_by_user_and_competition(YO, competicion.id)
    leida = InvitacionPendiente(invitacion.id, invitacion.expires_at, invitacion.created_at)

    assert await _ve(uow, competicion) is True
    assert (
        await _ve(uow, competicion, su_inscripcion=suya, inscripcion_leida=True, invitacion=leida)
        is True
    )
