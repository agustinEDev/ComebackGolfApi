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
| L1   | en lote: la misma regla, y la solicitud aparte              |       |
"""

from datetime import date
from uuid import uuid4

import pytest

from src.modules.competition.application.services.quien_ve_la_privada import (
    en_lote,
    la_ve,
    la_ve_o_la_pidio,
)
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
    # La que pasa quien llama sale de `pendiente_de`, que ya no la da
    async with uow:
        assert (
            await uow.invitations.pendiente_de(YO, None, competicion.id, leida.expires_at) is None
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


async def _lote(uow, competiciones, quien=YO, **kwargs):
    async with uow:
        return await en_lote(uow, competiciones, quien, **kwargs)


async def test_in_batch_the_same_rule_with_the_request_apart():
    """
    L1. Given privados con cada situación y uno público
    When: se aplica la regla en lote
    Then: enteras las que ve por `la_ve`; la de solo su solicitud, aparte; el resto, nada
    """
    uow = InMemoryUnitOfWork()
    publica, mia = await _torneo(uow, Visibility.PUBLIC), await _torneo(uow)
    aprobada, invitada, pedida, nada = [await _torneo(uow) for _ in range(4)]
    pedida_e_invitada, quitada_vieja, quitada_nueva = [await _torneo(uow) for _ in range(3)]
    mia_id = mia.id
    for competicion, estado in (
        (aprobada, "APPROVED"),
        (invitada, "INVITED"),
        (pedida, "REQUESTED"),
        (pedida_e_invitada, "REQUESTED"),
        (quitada_nueva, "QUITADO"),
    ):
        await _con(uow, competicion, estado)
    async with uow:
        for competicion in (pedida_e_invitada, quitada_vieja, quitada_nueva):
            await uow.invitations.add(_invitacion(competicion))
    await _con(uow, quitada_vieja, "QUITADO")
    todas = [publica, aprobada, invitada, pedida, nada, pedida_e_invitada]
    todas += [quitada_vieja, quitada_nueva]

    de_otro = await _lote(uow, [*todas, mia], ORGANIZADOR)
    lote = await _lote(uow, todas)
    async with uow:
        solicitud = await uow.enrollments.find_by_user_and_competition(YO, pedida.id)

    assert mia_id in de_otro.enteras
    assert lote.enteras == frozenset(
        c.id for c in (publica, aprobada, invitada, pedida_e_invitada, quitada_nueva)
    )
    assert lote.solicitudes == {pedida.id: solicitud}
    assert [c.id for c in todas if lote.sale(c)] == [
        c.id for c in (publica, aprobada, invitada, pedida, pedida_e_invitada, quitada_nueva)
    ]


async def test_in_batch_an_admin_sees_all_and_nobody_only_the_public():
    """L1. Given un público y un privado / When un admin, o sin saber quién / Then todo, o lo público."""
    uow = InMemoryUnitOfWork()
    publica, privada = await _torneo(uow, Visibility.PUBLIC), await _torneo(uow)

    de_admin = await _lote(uow, [publica, privada], es_admin=True)
    de_nadie = await _lote(uow, [publica, privada], None)

    assert de_admin.enteras == frozenset({publica.id, privada.id})
    assert (de_nadie.enteras, de_nadie.solicitudes) == (frozenset({publica.id}), {})


async def test_in_batch_an_invitation_to_the_verified_email_counts():
    """L1. Given una invitación a su correo verificado / When en lote con el correo / Then entera."""
    uow = InMemoryUnitOfWork()
    privada = await _torneo(uow)
    async with uow:
        await uow.invitations.add(
            Invitation.create(
                id=InvitationId.generate(),
                competition_id=privada.id,
                inviter_id=ORGANIZADOR,
                invitee_email="yo@test.com",
            )
        )

    con_correo = await _lote(uow, [privada], email="yo@test.com")
    sin_correo = await _lote(uow, [privada])

    assert (con_correo.enteras, sin_correo.enteras) == (frozenset({privada.id}), frozenset())


async def test_in_memory_an_invitation_older_than_a_removal_is_not_acceptable():
    """
    M1. Given una invitación pendiente suya y, después, el organizador le quita (ADR-066)
    When el repositorio en memoria responde lo mismo que el SQL
    Then ni `pendiente_de` ni `find_acceptable_ids` la dan; una de después, sí
    """
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    uow = InMemoryUnitOfWork()
    privada = await _torneo(uow)
    vieja = _invitacion(privada)
    async with uow:
        await uow.invitations.add(vieja)
    await _con(uow, privada, "QUITADO")
    nueva = _invitacion(privada)
    ahora = ahora_utc_sin_zona()

    async with uow:
        antes = await uow.invitations.pendiente_de(YO, None, privada.id, ahora)
        aceptables = await uow.invitations.find_acceptable_ids([vieja.id], ahora)
        await uow.invitations.add(nueva)
        despues = await uow.invitations.pendiente_de(YO, None, privada.id, ahora)
        aceptables_despues = await uow.invitations.find_acceptable_ids([vieja.id, nueva.id], ahora)

    assert (antes, aceptables) == (None, set())
    assert despues is not None and despues.id == nueva.id
    assert aceptables_despues == {nueva.id}


async def test_in_memory_live_invitations_leave_out_the_superseded_and_so_does_the_scope():
    """
    M2. Given una invitación viva suya y, después, el organizador le quita (ADR-066)
    When se piden sus torneos con invitación viva, si tiene una, y lo que ve de los inscritos
    Then ni el torneo ni la invitación cuentan, y no ve a nadie (NADA)
    """
    from src.modules.competition.application.services.quien_ve_los_inscritos import (
        Alcance,
        alcance_de,
    )
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    uow = InMemoryUnitOfWork()
    privada = await _torneo(uow)
    async with uow:
        await uow.invitations.add(_invitacion(privada))
    await _con(uow, privada, "QUITADO")
    ahora = ahora_utc_sin_zona()

    async with uow:
        torneos = await uow.invitations.competiciones_con_invitacion_pendiente(YO, None, ahora)
        tiene = await uow.invitations.tiene_invitacion_viva(YO, None, privada.id, ahora)
        alcance = await alcance_de(uow, privada, YO, ahora=ahora)

    assert (torneos, tiene, alcance) == (set(), False, Alcance.NADA)


@pytest.mark.parametrize(
    ("estado", "esperado"),
    [("REQUESTED", True), ("APPROVED", True), ("QUITADO", False), (None, False)],
)
async def test_the_summary_rule_sees_the_whole_or_the_request(estado, esperado):
    """L2. Given su inscripción / When la regla del resumen / Then la ve o la pidió."""
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    if estado is not None:
        await _con(uow, competicion, estado)

    async with uow:
        assert await la_ve_o_la_pidio(uow, competicion, YO) is esperado
