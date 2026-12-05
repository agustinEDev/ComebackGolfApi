"""
Las aperturas de la anotación avisadas al móvil, contra PostgreSQL (ADR-063).

| Caso | Situación                                              | Resultado                     |
|------|--------------------------------------------------------|-------------------------------|
| A1   | rondas de hoy, de otra semana y de una competición no  | solo la de hoy, en juego      |
|      | en juego                                               |                               |
| A2   | dos procesos marcan la misma apertura a la vez         | solo uno la marca             |
| A3   | la vuelta de verdad, dos veces                         | un BADGE por jugador con      |
|      |                                                        | token, una sola vez           |
| A4   | purgar                                                 | solo las marcas viejas        |
| A5   | borrar la ronda                                        | sus marcas, en cascada        |
| A6   | una franja de stroke play recién creada (sigue en      | es candidata: su partida abre |
|      | PENDING_TEAMS), y una sesión Ryder sin programar       | a la hora; la sesión, no      |
| C1   | pendientes caducadas en la ventana, fuera, aceptada,   | solo las caducadas en la      |
|      | en espera, ya avisada; otra vuelta                     | ventana, una vez              |
| C2   | dos procesos marcan a la vez                           | cada una, solo uno            |
| C3   | la invitación vuelve a tener plazo y caduca otra vez   | se avisa otra vez             |
| C4   | la vuelta de verdad: a una cuenta con token y a un     | un BADGE para cada una, una   |
|      | correo verificado                                      | sola vez                      |
| C5   | purgar y borrar la invitación                          | nada queda                    |
"""

import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.competition.application.services.avisa_de_las_aperturas import (
    AvisaDeLasAperturas,
)
from src.modules.competition.application.services.avisa_de_las_invitaciones_caducadas import (
    AvisaDeLasInvitacionesCaducadas,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.aperturas_avisadas import (
    SQLAlchemyAperturasAvisadas,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.competition_unit_of_work import (
    SQLAlchemyCompetitionUnitOfWork,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.invitaciones_caducadas import (
    SQLAlchemyInvitacionesCaducadas,
)
from src.modules.competition.infrastructure.services.competition_timezone_from_course import (
    CompetitionTimezoneFromCourse,
)
from src.modules.golf_course.infrastructure.persistence.repositories.golf_course_repository import (
    GolfCourseRepository,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.push_outbox_repository import (
    SQLAlchemyPushOutboxRepository,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_lo_que_espera_al_jugador_en_postgres import (
    HOY,
    _campo,
    _competicion,
    _invitacion,
    _partido,
    _persona,
    _ronda,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

ABRE = datetime(2026, 12, 5, 5, 0)


async def _programada(s, competicion, campo, dia=HOY):
    ronda = await _ronda(s, competicion, campo, dia)
    await s.execute(
        text("UPDATE rounds SET status = 'SCHEDULED' WHERE id = :id"), {"id": str(ronda.id.value)}
    )
    return ronda


async def _con_token(s, user_id, token: str) -> None:
    await s.execute(
        text(
            "INSERT INTO user_devices (id, user_id, device_name, user_agent, ip_address,"
            " fingerprint_hash, is_active, last_used_at, created_at)"
            " VALUES (:d, :u, 'iPhone', 'ua', '1.2.3.4', :f, true, now(), now())"
        ),
        {"d": f"{token[:8]}-0000-0000-0000-000000000000", "u": str(user_id.value), "f": token},
    )
    await s.execute(
        text(
            "INSERT INTO push_tokens (device_id, platform, token, apns_environment,"
            " created_at, updated_at) VALUES (:d, 'IOS', :t, 'production', now(), now())"
        ),
        {"d": f"{token[:8]}-0000-0000-0000-000000000000", "t": token},
    )


async def test_a1_candidates_are_rounds_in_the_window_of_competitions_in_play(db_session):
    """A1. Given rondas de hoy, de dentro de una semana y de una en borrador / Then la de hoy."""
    org = await _persona(db_session)
    campo = await _campo(db_session, org)
    en_juego = await _competicion(db_session, org, "IN_PROGRESS")
    borrador = await _competicion(db_session, org, "DRAFT")
    hoy = await _programada(db_session, en_juego, campo)
    await _programada(db_session, en_juego, campo, HOY + timedelta(days=7))
    await _programada(db_session, borrador, campo)

    rondas = await SQLAlchemyAperturasAvisadas(db_session).rondas_entre(
        HOY - timedelta(days=1), HOY + timedelta(days=1)
    )

    assert [r.id for r in rondas] == [hoy.id]


async def test_a2_two_processes_mark_the_same_opening_only_once(db_session):
    """A2. Given una ronda / When dos sesiones la marcan a la vez / Then solo una gana."""
    org = await _persona(db_session)
    campo = await _campo(db_session, org)
    ronda = await _programada(db_session, await _competicion(db_session, org, "IN_PROGRESS"), campo)
    await db_session.commit()

    async def marca():
        async with AsyncSession(db_session.bind) as sesion:
            hecho = await SQLAlchemyAperturasAvisadas(sesion).marca([(ronda.id, ABRE)], ABRE)
            await asyncio.sleep(0.2)
            await sesion.commit()
            return hecho

    resultados = await asyncio.gather(marca(), marca())

    assert sorted(len(r) for r in resultados) == [0, 1]


async def test_a3_real_pass_badges_players_with_a_token_once(db_session):
    """
    A3. Given una ronda de mañana de hoy en Madrid con un partido de Ana (con token) y
        Luis (sin token)
    When: Pasa la vuelta a las 6:01 de Madrid, y otra después
    Then: Un BADGE para Ana, y la segunda vuelta no añade nada
    """
    org = await _persona(db_session)
    ana, luis = await _persona(db_session), await _persona(db_session)
    campo = await _campo(db_session, org)
    await db_session.execute(
        text("UPDATE golf_courses SET timezone = 'Europe/Madrid' WHERE id = :id"),
        {"id": str(campo.value)},
    )
    ronda = await _programada(db_session, await _competicion(db_session, org, "IN_PROGRESS"), campo)
    await _partido(db_session, ronda, ana, luis, en_juego=False)
    await _con_token(db_session, ana, "a3" * 32)
    await db_session.commit()
    seis_y_uno = datetime.combine(HOY, datetime.min.time()).replace(hour=6, minute=1)
    madrid = seis_y_uno.replace(tzinfo=ZoneInfo("Europe/Madrid"))
    ahora = madrid.astimezone(UTC).replace(tzinfo=None)

    async def vuelta():
        async with AsyncSession(db_session.bind) as sesion:
            uow = SQLAlchemyCompetitionUnitOfWork(sesion)
            return await AvisaDeLasAperturas(
                uow,
                SQLAlchemyAperturasAvisadas(sesion),
                CompetitionTimezoneFromCourse(GolfCourseRepository(sesion), uow.competitions),
                SQLAlchemyPushOutboxRepository(sesion),
                reloj=lambda: ahora,
            ).execute()

    primera = await vuelta()
    segunda = await vuelta()

    filas = (await db_session.execute(text("select user_id, kind from push_outbox"))).all()
    assert [(f.user_id.strip(), f.kind) for f in filas] == [(str(ana.value), "BADGE")]
    assert (primera.aperturas, segunda.aperturas) == (1, 0)


async def test_a4_a5_purge_old_marks_and_cascade_from_the_round(db_session):
    """A4-A5. Given marcas vieja y nueva / When se purga y se borra la ronda / Then nada queda."""
    org = await _persona(db_session)
    campo = await _campo(db_session, org)
    ronda = await _programada(db_session, await _competicion(db_session, org, "IN_PROGRESS"), campo)
    aperturas = SQLAlchemyAperturasAvisadas(db_session)
    marcadas = await aperturas.marca(
        [(ronda.id, ABRE - timedelta(days=8)), (ronda.id, ABRE), (ronda.id, ABRE)], ABRE
    )
    assert marcadas == {(ronda.id, ABRE - timedelta(days=8)), (ronda.id, ABRE)}
    assert await aperturas.marca([(ronda.id, ABRE)], ABRE) == set()

    assert await aperturas.purga(ABRE - timedelta(days=7)) == 1
    await db_session.execute(text("DELETE FROM rounds WHERE id = :id"), {"id": str(ronda.id.value)})
    restantes = await db_session.execute(text("select count(*) from round_opening_notices"))
    assert restantes.scalar_one() == 0


async def _caduca(s, competicion, org, cuando, *, estado="PENDING", **quien):
    invitacion = await _invitacion(s, competicion, org, **quien)
    await s.execute(
        text("UPDATE invitations SET status = :e, expires_at = :c WHERE id = :id"),
        {"e": estado, "c": cuando, "id": str(invitacion.id.value)},
    )
    return invitacion


async def test_c1_only_pending_expired_in_the_window_and_once(db_session):
    """
    C1. Given pendientes caducadas hace un minuto y hace dos días, una aún viva, una
        aceptada y una en espera caducadas hace un minuto
    When: Se marcan las del último día, dos veces
    Then: Solo la caducada hace un minuto, con su invitado; la segunda vez, nada
    """
    s = db_session
    org, ana = await _persona(s), await _persona(s)
    competicion = await _competicion(s, org, "ACTIVE")
    minuto = ABRE - timedelta(minutes=1)
    await _caduca(s, competicion, org, minuto, user=ana, email="c1@example.com")
    await _caduca(s, competicion, org, ABRE - timedelta(days=2), user=ana)
    await _caduca(s, competicion, org, ABRE + timedelta(days=1), user=ana)
    await _caduca(s, competicion, org, minuto, estado="ACCEPTED", user=ana)
    await _caduca(s, competicion, org, minuto, estado="ON_HOLD", user=ana)
    caducadas = SQLAlchemyInvitacionesCaducadas(s)

    primera = await caducadas.marca_las_caducadas(ABRE - timedelta(days=1), ABRE, ABRE, 500)
    segunda = await caducadas.marca_las_caducadas(ABRE - timedelta(days=1), ABRE, ABRE, 500)

    assert [(i.user_id, i.email) for i in primera] == [(ana, "c1@example.com")]
    assert segunda == []


async def test_c1_a_full_batch_of_marked_ones_does_not_block_the_rest(db_session):
    """C1. Given tres caducadas / When se marcan de una en una / Then cada vuelta, la siguiente."""
    s = db_session
    org, ana = await _persona(s), await _persona(s)
    competicion = await _competicion(s, org, "ACTIVE")
    for minutos in (3, 2, 1):
        await _caduca(s, competicion, org, ABRE - timedelta(minutes=minutos), user=ana)
    caducadas = SQLAlchemyInvitacionesCaducadas(s)

    vueltas = [
        len(await caducadas.marca_las_caducadas(ABRE - timedelta(days=1), ABRE, ABRE, 1))
        for _ in range(4)
    ]

    assert vueltas == [1, 1, 1, 0]


async def test_c2_two_processes_mark_each_expiry_only_once(db_session):
    """C2. Given una caducada / When dos sesiones la marcan a la vez / Then solo una la tiene."""
    org, ana = await _persona(db_session), await _persona(db_session)
    competicion = await _competicion(db_session, org, "ACTIVE")
    await _caduca(db_session, competicion, org, ABRE - timedelta(minutes=1), user=ana)
    await db_session.commit()

    async def marca():
        async with AsyncSession(db_session.bind) as sesion:
            hechas = await SQLAlchemyInvitacionesCaducadas(sesion).marca_las_caducadas(
                ABRE - timedelta(days=1), ABRE, ABRE, 500
            )
            await asyncio.sleep(0.2)
            await sesion.commit()
            return len(hechas)

    resultados = await asyncio.gather(marca(), marca())

    assert sorted(resultados) == [0, 1]


async def test_c3_a_new_deadline_that_expires_is_notified_again(db_session):
    """C3. Given una caducada y avisada / When vuelve a tener plazo y caduca / Then otra vez."""
    s = db_session
    org, ana = await _persona(s), await _persona(s)
    competicion = await _competicion(s, org, "ACTIVE")
    invitacion = await _caduca(s, competicion, org, ABRE - timedelta(days=8), user=ana)
    caducadas = SQLAlchemyInvitacionesCaducadas(s)
    antes = ABRE - timedelta(days=8)
    assert len(await caducadas.marca_las_caducadas(antes - timedelta(days=1), antes, antes, 9))

    await s.execute(
        text("UPDATE invitations SET expires_at = :c WHERE id = :id"),
        {"c": ABRE - timedelta(minutes=1), "id": str(invitacion.id.value)},
    )

    assert len(await caducadas.marca_las_caducadas(ABRE - timedelta(days=1), ABRE, ABRE, 9)) == 1


async def test_c4_real_pass_badges_the_account_and_the_verified_email_once(db_session):
    """
    C4. Given una invitación caducada a la cuenta de Ana y otra solo al correo (verificado)
        de Luis, los dos con token
    When: Pasa la vuelta de verdad, y otra después
    Then: Un BADGE para cada uno, sin actor, y la segunda vuelta no añade nada
    """
    s = db_session
    org = await _persona(s)
    ana, luis = await _persona(s), await _persona(s, "c4-luis@example.com")
    competicion = await _competicion(s, org, "ACTIVE")
    await _caduca(s, competicion, org, ABRE - timedelta(minutes=1), user=ana)
    await _caduca(s, competicion, org, ABRE - timedelta(minutes=1), email="c4-luis@example.com")
    await _con_token(s, ana, "c4" * 32)
    await _con_token(s, luis, "c5" * 32)
    await s.commit()

    async def vuelta():
        async with AsyncSession(db_session.bind) as sesion:
            return await AvisaDeLasInvitacionesCaducadas(
                SQLAlchemyCompetitionUnitOfWork(sesion),
                SQLAlchemyInvitacionesCaducadas(sesion),
                SQLAlchemyUserRepository(sesion),
                SQLAlchemyPushOutboxRepository(sesion),
                reloj=lambda: ABRE,
            ).execute()

    primera, segunda = await vuelta(), await vuelta()

    filas = (
        await db_session.execute(text("select user_id, kind, actor_id from push_outbox"))
    ).all()
    assert sorted((f.user_id.strip(), f.kind, f.actor_id) for f in filas) == sorted(
        [(str(ana.value), "BADGE", None), (str(luis.value), "BADGE", None)]
    )
    assert (primera, segunda) == (2, 0)


async def test_c5_purge_old_marks_and_cascade_from_the_invitation(db_session):
    """C5. Given marcas vieja y nueva / When se purga y se borra la invitación / Then nada."""
    s = db_session
    org, ana = await _persona(s), await _persona(s)
    competicion = await _competicion(s, org, "ACTIVE")
    invitacion = await _caduca(s, competicion, org, ABRE - timedelta(days=9), user=ana)
    caducadas = SQLAlchemyInvitacionesCaducadas(s)
    viejo = ABRE - timedelta(days=9)
    await caducadas.marca_las_caducadas(viejo - timedelta(days=1), viejo, viejo, 9)
    await s.execute(
        text("UPDATE invitations SET expires_at = :c WHERE id = :id"),
        {"c": ABRE - timedelta(minutes=1), "id": str(invitacion.id.value)},
    )
    await caducadas.marca_las_caducadas(ABRE - timedelta(days=1), ABRE, ABRE, 9)

    assert await caducadas.purga(ABRE - timedelta(days=7)) == 1
    await s.execute(
        text("DELETE FROM invitations WHERE id = :id"), {"id": str(invitacion.id.value)}
    )
    restantes = await s.execute(text("select count(*) from invitation_expiry_notices"))
    assert restantes.scalar_one() == 0


async def test_a6_a_stroke_play_tee_window_is_a_candidate_whatever_its_round_status(db_session):
    """
    A6. Given una franja creada como siempre (Round.create_franja: se queda en PENDING_TEAMS)
        y una sesión Ryder sin programar, las dos de hoy en una competición en juego
    When: Se piden las candidatas
    Then: La franja sí (sus partidas abren a su hora, como cuenta el número); la sesión, no
    """
    from datetime import time

    from src.modules.competition.domain.value_objects.hoja_de_salidas import HojaDeSalidas

    org = await _persona(db_session)
    campo = await _campo(db_session, org)
    competicion = await _competicion(db_session, org, "IN_PROGRESS")
    franja = await _ronda(
        db_session, competicion, campo, hoja=HojaDeSalidas(time(9), time(10), 5, 4)
    )
    await _ronda(db_session, competicion, campo)

    rondas = await SQLAlchemyAperturasAvisadas(db_session).rondas_entre(
        HOY - timedelta(days=1), HOY + timedelta(days=1)
    )

    assert [r.id for r in rondas] == [franja.id]
