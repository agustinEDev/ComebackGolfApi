"""
Las lecturas del número del icono contra PostgreSQL (ADR-063), y que no se separan de
las reglas del dominio que reproducen.

| Caso | Lectura                  | Situación                                          | Esperado |
|------|--------------------------|----------------------------------------------------|----------|
| Q1   | invitaciones             | pendiente por cuenta, por correo, la misma por las | 2, igual |
|      |                          | dos, en espera, caducada, aceptada                 | al dominio |
| Q2   | invitaciones             | el correo sin verificar (None)                     | solo la de la cuenta |
| Q3   | solicitudes por aprobar  | 2 REQUESTED en una ACTIVE suya, 1 en otra ACTIVE   | 2 (una por |
|      |                          | suya, 1 en su CLOSED y 1 en la de otro             | competición) |
| Q4   | sesiones sin partidos    | con motivo en juego, sin motivo, en ACTIVE         | 1, igual al caso de uso |
| Q5   | pistas                   | nada                                               | ninguna  |
| Q6   | pistas                   | capitán con sesión esperando partidos              | sobres   |
| Q7   | pistas                   | inscrito en una CLOSED con actualización           | hándicaps |
| Q8   | pistas                   | plaza asignada sin ver / ya vista                  | plazas / no |
| Q9   | partidos abiertos        | en juego, de hoy, de la semana que viene, de otro, | 2        |
|      |                          | de una competición ACTIVE                          |          |
| Q10  | hoyos por validar        | apuntado por el jugador y sin validar / validado   | solo el primero |
| Q11  | partidas abiertas        | por validar según `Partida.may_mark`               | igual al dominio |
| Q12  | zonas de los campos      | con zona, sin zona, inexistente                    | una consulta ligera |
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from src.modules.competition.application.use_cases.list_my_sessions_without_matches_use_case import (
    ListMySessionsWithoutMatchesUseCase,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_name import CompetitionName
from src.modules.competition.domain.value_objects.date_range import DateRange
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.estado_de_tarjeta import EstadoDeTarjeta
from src.modules.competition.domain.value_objects.hoja_de_salidas import HojaDeSalidas
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.jugador_de_partida import JugadorDePartida
from src.modules.competition.domain.value_objects.location import Location
from src.modules.competition.domain.value_objects.match_player import MatchPlayer
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.competition.infrastructure.persistence.sqlalchemy.competition_repository import (
    SQLAlchemyCompetitionRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.competition_unit_of_work import (
    SQLAlchemyCompetitionUnitOfWork,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.enrollment_repository import (
    SQLAlchemyEnrollmentRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.invitation_repository import (
    SQLAlchemyInvitationRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.lo_que_espera_al_jugador import (
    SQLAlchemyLoQueEsperaAlJugador,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.match_repository import (
    SQLAlchemyMatchRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.partida_repository import (
    SQLAlchemyPartidaRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.round_repository import (
    SQLAlchemyRoundRepository,
)
from src.modules.competition.infrastructure.services.competition_timezone_from_course import (
    CompetitionTimezoneFromCourse,
)
from src.modules.golf_course.domain.entities.golf_course import GolfCourse
from src.modules.golf_course.domain.entities.hole import Hole
from src.modules.golf_course.domain.entities.tee import Tee
from src.modules.golf_course.domain.value_objects.course_type import CourseType
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.golf_course.infrastructure.persistence.repositories.golf_course_repository import (
    GolfCourseRepository,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.play_mode import PlayMode

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

HOY = date.today()  # noqa: DTZ011 - la ventana del test, alrededor de hoy
VENTANA = (HOY - timedelta(days=1), HOY + timedelta(days=1))


async def _persona(s, email: str | None = None) -> UserId:
    user_id = UserId.generate()
    ahora = ahora_utc_sin_zona()
    await s.execute(
        text(
            "INSERT INTO users (id, first_name, last_name, email, password, created_at,"
            " updated_at, email_verified, failed_login_attempts, is_admin)"
            " VALUES (:id, 'Ana', 'Golf', :email, '$2b$04$x', :a, :a, true, 0, false)"
        ),
        {"id": str(user_id.value), "email": email or f"q-{user_id.value}@example.com", "a": ahora},
    )
    return user_id


async def _campo(s, creador: UserId):
    campo = GolfCourse.create(
        name=f"Club {uuid4().hex[:6]}",
        country_code=CountryCode("ES"),
        course_type=CourseType.STANDARD_18,
        creator_id=creador,
        tees=[
            Tee(
                color=TeeColor.YELLOW,
                gender=Gender.MALE,
                identifier="Yellow",
                course_rating=70.0,
                slope_rating=125,
            )
        ],
        holes=[Hole(number=i, par=4, stroke_index=i) for i in range(1, 19)],
    )
    campo.approve()
    await GolfCourseRepository(s).save(campo)
    return campo.id


async def _competicion(s, creador: UserId, estado: str) -> Competition:
    competicion = Competition.create(
        id=CompetitionId(uuid4()),
        creator_id=creador,
        name=CompetitionName(f"Copa {uuid4().hex[:6]}"),
        dates=DateRange(start_date=HOY, end_date=HOY + timedelta(days=2)),
        location=Location(main_country=CountryCode("ES")),
        play_mode=PlayMode.SCRATCH,
        team_1_name="A",
        team_2_name="B",
    )
    await SQLAlchemyCompetitionRepository(s).add(competicion)
    await s.flush()
    await s.execute(
        text("UPDATE competitions SET status = :e WHERE id = :id"),
        {"e": estado, "id": str(competicion.id.value)},
    )
    return competicion


async def _ronda(s, competicion: Competition, campo, dia: date = HOY, hoja=None) -> Round:
    if hoja is None:
        ronda = Round.create(competicion.id, campo, dia, SessionType.MORNING, MatchFormat.SINGLES)
    else:
        ronda = Round.create_franja(competicion.id, campo, dia, SessionType.MORNING, hoja)
    await SQLAlchemyRoundRepository(s).add(ronda)
    await s.flush()
    return ronda


def _jugador(user_id: UserId) -> MatchPlayer:
    return MatchPlayer.create(
        user_id=user_id,
        playing_handicap=0,
        tee_color=TeeColor.YELLOW,
        strokes_received=[],
        tee_gender=Gender.MALE,
    )


async def _partido(s, ronda: Round, a: UserId, b: UserId, *, en_juego: bool) -> Match:
    partido = Match.create(ronda.id, 1, [_jugador(a)], [_jugador(b)])
    if en_juego:
        partido.start()
    await SQLAlchemyMatchRepository(s).add(partido)
    await s.flush()
    return partido


async def _invitacion(s, competicion, quien, *, user=None, email="x@example.com") -> Invitation:
    invitacion = Invitation.create(
        id=InvitationId(uuid4()),
        competition_id=competicion.id,
        inviter_id=quien,
        invitee_email=email,
        invitee_user_id=user,
    )
    await SQLAlchemyInvitationRepository(s).add(invitacion)
    await s.flush()
    return invitacion


async def test_q1_invitations_count_matches_domain_rule(db_session):
    """
    Q1. Given una pendiente por cuenta, una por correo, una a la vez por cuenta y por
        correo, una en espera, una caducada y una aceptada
    When: Se piden las por contestar
    Then: Sus 3 ids, una vez cada una: lo mismo que dice el dominio (pendiente y sin
          caducar) de sus invitaciones
    """
    s = db_session
    yo = await _persona(s, "q1@example.com")
    org = await _persona(s)
    competicion = await _competicion(s, org, "ACTIVE")
    await _invitacion(s, competicion, org, user=yo)
    await _invitacion(s, competicion, org, email="q1@example.com")
    await _invitacion(s, competicion, org, user=yo, email="q1@example.com")
    for estado, caduca in (
        ("ON_HOLD", None),
        ("PENDING", datetime(2020, 1, 1)),
        ("ACCEPTED", None),
    ):
        otra = await _invitacion(s, competicion, org, user=yo)
        await s.execute(
            text(
                "UPDATE invitations SET status = :e, expires_at = coalesce(:c, expires_at)"
                " WHERE id = :id"
            ),
            {"e": estado, "c": caduca, "id": str(otra.id.value)},
        )
    ahora = ahora_utc_sin_zona()

    ids = await SQLAlchemyLoQueEsperaAlJugador(s).invitaciones_por_contestar(
        yo, "q1@example.com", ahora
    )

    repo = SQLAlchemyInvitationRepository(s)
    s.expire_all()
    todas = {
        i.id: i
        for i in await repo.find_by_invitee_user_id(yo, limit=100)
        + await repo.find_by_invitee_email("q1@example.com", limit=100)
    }
    dominio = {str(i.id.value) for i in todas.values() if i.is_pending() and not i.is_expired()}
    assert sorted(ids) == sorted(dominio)
    assert len(dominio) == 3


async def test_q2_invitations_without_verified_email_only_by_account(db_session):
    """Q2. Given una por cuenta y otra por correo / When sin correo verificado / Then 1."""
    s = db_session
    yo = await _persona(s, "q2@example.com")
    org = await _persona(s)
    competicion = await _competicion(s, org, "ACTIVE")
    await _invitacion(s, competicion, org, user=yo)
    await _invitacion(s, competicion, org, email="q2@example.com")

    ids = await SQLAlchemyLoQueEsperaAlJugador(s).invitaciones_por_contestar(
        yo, None, ahora_utc_sin_zona()
    )

    assert len(ids) == 1


async def test_q3_enrollment_requests_count_once_per_own_active_competition(db_session):
    """
    Q3. Given dos REQUESTED en una ACTIVE mía, una en otra ACTIVE mía, una en mi CLOSED y
        una en la ACTIVE de otro
    When: Se cuentan las solicitudes por aprobar
    Then: las tres mías de ACTIVE, de dos competiciones (una por competición en el número,
          como la tarjeta de la web)
    """
    s = db_session
    yo, otro = await _persona(s), await _persona(s)
    for creador, estado, solicitudes in (
        (yo, "ACTIVE", 2),
        (yo, "ACTIVE", 1),
        (yo, "CLOSED", 1),
        (otro, "ACTIVE", 1),
    ):
        competicion = await _competicion(s, creador, estado)
        for _ in range(solicitudes):
            await SQLAlchemyEnrollmentRepository(s).add(
                Enrollment.request(EnrollmentId(uuid4()), competicion.id, await _persona(s))
            )
    await s.flush()

    solicitudes = await SQLAlchemyLoQueEsperaAlJugador(s).solicitudes_por_aprobar(yo)
    # Cada una (competición, jugador): tres, de dos competiciones
    assert len(solicitudes) == 3
    assert len({c for c, _ in solicitudes}) == 2


async def test_q4_sessions_without_matches_match_the_use_case(db_session):
    """
    Q4. Given en mi CLOSED una sesión con motivo y otra sin él, y en mi ACTIVE otra con
        motivo
    When: Se cuentan
    Then: 1, lo mismo que ListMySessionsWithoutMatchesUseCase
    """
    s = db_session
    yo = await _persona(s)
    campo = await _campo(s, yo)
    motivo = '{"reason": "MISSING_GENDER", "players": []}'
    for estado, con_motivo in (("CLOSED", True), ("CLOSED", False), ("ACTIVE", True)):
        competicion = await _competicion(s, yo, estado)
        ronda = await _ronda(s, competicion, campo)
        if con_motivo:
            await s.execute(
                text("UPDATE rounds SET match_generation_block = CAST(:m AS jsonb) WHERE id = :id"),
                {"m": motivo, "id": str(ronda.id.value)},
            )
    await s.commit()

    cuenta = await SQLAlchemyLoQueEsperaAlJugador(s).sesiones_sin_partidos(yo)
    caso = await ListMySessionsWithoutMatchesUseCase(SQLAlchemyCompetitionUnitOfWork(s)).execute(yo)

    assert cuenta == len(caso) == 1


async def test_q5_hints_without_anything_are_all_false(db_session):
    """Q5. Given un jugador sin nada / Then ninguna pista."""
    s = db_session
    yo = await _persona(s)

    pistas = await SQLAlchemyLoQueEsperaAlJugador(s).pistas(yo)

    assert (pistas.sobres, pistas.handicaps, pistas.plazas) == (False, False, False)


async def test_q6_hint_envelopes_for_captain_with_session_waiting_matches(db_session):
    """
    Q6. Given capitán de una Ryder por sobres con una sesión esperando partidos
    When: Se piden las pistas
    Then: Sobres sí; con la sesión ya con partidos, no
    """
    s = db_session
    yo = await _persona(s)
    campo = await _campo(s, yo)
    competicion = await _competicion(s, yo, "CLOSED")
    await s.execute(
        text(
            "UPDATE competitions SET setup_mode = 'RYDER_CUP', team_a_captain_id = :u"
            " WHERE id = :id"
        ),
        {"u": str(yo.value), "id": str(competicion.id.value)},
    )
    ronda = await _ronda(s, competicion, campo)
    consulta = SQLAlchemyLoQueEsperaAlJugador(s)

    await s.execute(
        text("UPDATE rounds SET status = 'PENDING_MATCHES' WHERE id = :id"),
        {"id": str(ronda.id.value)},
    )
    con_sesion = await consulta.pistas(yo)
    await s.execute(
        text("UPDATE rounds SET status = 'SCHEDULED' WHERE id = :id"), {"id": str(ronda.id.value)}
    )
    sin_sesion = await consulta.pistas(yo)

    assert con_sesion.sobres is True
    assert sin_sesion.sobres is False


async def test_q7_hint_handicaps_for_enrolled_player_in_closed_competition(db_session):
    """
    Q7. Given inscrito en una CLOSED con una actualización de hándicaps
    When: Se piden las pistas
    Then: Hándicaps sí; con la competición ya empezada, no
    """
    s = db_session
    yo, org = await _persona(s), await _persona(s)
    competicion = await _competicion(s, org, "CLOSED")
    inscripcion = Enrollment.request(EnrollmentId(uuid4()), competicion.id, yo)
    inscripcion.approve()
    await SQLAlchemyEnrollmentRepository(s).add(inscripcion)
    await s.flush()
    await s.execute(
        text(
            "INSERT INTO handicap_updates (id, competition_id, origin, status, created_at)"
            " VALUES (:id, :c, 'CLOSE', 'COMPLETED', now())"
        ),
        {"id": str(uuid4()), "c": str(competicion.id.value)},
    )
    consulta = SQLAlchemyLoQueEsperaAlJugador(s)

    cerrada = await consulta.pistas(yo)
    await s.execute(
        text("UPDATE competitions SET status = 'IN_PROGRESS' WHERE id = :id"),
        {"id": str(competicion.id.value)},
    )
    empezada = await consulta.pistas(yo)

    assert cerrada.handicaps is True
    assert empezada.handicaps is False


async def test_q8_hint_places_only_unacknowledged_from_waiting_list(db_session):
    """
    Q8. Given una plaza asignada desde la lista de espera y sin ver
    When: Se piden las pistas
    Then: Plazas sí; vista, no
    """
    s = db_session
    yo, org = await _persona(s), await _persona(s)
    campo = await _campo(s, org)
    competicion = await _competicion(s, org, "CLOSED")
    franja = await _ronda(s, competicion, campo, hoja=HojaDeSalidas(time(9), time(10), 5, 4))
    plaza = str(uuid4())
    await s.execute(
        text(
            "INSERT INTO tee_window_places (id, competition_id, round_id, user_id, created_at,"
            " from_waiting_list_at) VALUES (:id, :c, :r, :u, now(), now())"
        ),
        {
            "id": plaza,
            "c": str(competicion.id.value),
            "r": str(franja.id.value),
            "u": str(yo.value),
        },
    )
    consulta = SQLAlchemyLoQueEsperaAlJugador(s)

    sin_ver = await consulta.pistas(yo)
    await s.execute(
        text("UPDATE tee_window_places SET acknowledged_at = now() WHERE id = :id"), {"id": plaza}
    )
    vista = await consulta.pistas(yo)

    assert sin_ver.plazas is True
    assert vista.plazas is False


async def test_q9_open_matches_only_in_play_or_scheduled_in_window(db_session):
    """
    Q9. Given en una competición en juego: un partido mío en juego, uno mío de hoy, uno mío
        de la semana que viene y uno de otros; y en una ACTIVE uno mío en juego
    When: Se piden los abiertos
    Then: Los dos primeros
    """
    s = db_session
    yo, rival, org = await _persona(s), await _persona(s), await _persona(s)
    campo = await _campo(s, org)
    en_juego = await _competicion(s, org, "IN_PROGRESS")
    activa = await _competicion(s, org, "ACTIVE")
    hoy = await _ronda(s, en_juego, campo)
    luego = await _ronda(s, en_juego, campo, dia=HOY + timedelta(days=7))
    de_activa = await _ronda(s, activa, campo)
    esperados = {
        (await _partido(s, hoy, yo, rival, en_juego=True)).id,
        (await _partido(s, hoy, yo, rival, en_juego=False)).id,
    }
    await _partido(s, luego, yo, rival, en_juego=False)
    await _partido(s, hoy, rival, org, en_juego=True)
    await _partido(s, de_activa, yo, rival, en_juego=True)

    abiertos = await SQLAlchemyLoQueEsperaAlJugador(s).partidos_abiertos(yo, *VENTANA)

    assert {p.id for p in abiertos} == esperados


async def test_q10_holes_to_validate_only_own_submitted_not_validated(db_session):
    """
    Q10. Given el hoyo 1 del rival apuntado por él y sin validar, el mío ya validado y
         uno sin apuntar por su jugador
    When: Se piden los hoyos por validar
    Then: Solo el rival en ese partido
    """
    s = db_session
    yo, rival, org = await _persona(s), await _persona(s), await _persona(s)
    campo = await _campo(s, org)
    competicion = await _competicion(s, org, "IN_PROGRESS")
    partido = await _partido(s, await _ronda(s, competicion, campo), yo, rival, en_juego=True)
    for quien, propio, validado in ((rival, True, False), (yo, True, True), (org, False, False)):
        await s.execute(
            text(
                "INSERT INTO hole_scores (id, match_id, hole_number, player_user_id, team,"
                " own_score, own_submitted, marker_submitted, strokes_received,"
                " validation_status, created_at, updated_at) VALUES (:id, :m, 1, :u, 'B', 4,"
                " :p, :v, 0, 'PENDING', now(), now())"
            ),
            {
                "id": str(uuid4()),
                "m": str(partido.id.value),
                "u": str(quien.value),
                "p": propio,
                "v": validado,
            },
        )

    por_validar = await SQLAlchemyLoQueEsperaAlJugador(s).hoyos_por_validar([partido.id])

    assert por_validar == {(partido.id, rival)}


def _en_partida(user_id: UserId) -> JugadorDePartida:
    return JugadorDePartida(
        user_id=user_id,
        handicap=Decimal("10.0"),
        playing_handicap=0,
        tee_color=TeeColor.YELLOW,
        tee_gender=Gender.MALE,
        golpes_por_hoyo=(0,) * 18,
        par_por_hoyo=(4,) * 18,
    )


async def test_q11_open_tee_groups_holes_to_validate_match_may_mark(db_session):
    """
    Q11. Given una partida en juego de tres, y un hoyo de cada uno apuntado por él sin
         validar
    When: Se piden las partidas abiertas de cada jugador
    Then: Cada una dice que tiene hoyos por validar, igual que `Partida.may_mark` sobre
          esos hoyos; ya validado o sin apuntar por su jugador, ninguna
    """
    s = db_session
    org = await _persona(s)
    jugadores = [await _persona(s) for _ in range(3)]
    campo = await _campo(s, org)
    competicion = await _competicion(s, org, "IN_PROGRESS")
    franja = await _ronda(s, competicion, campo, hoja=HojaDeSalidas(time(9), time(10), 5, 4))
    partida = Partida.crear(competicion.id, franja.id, 1, [_en_partida(j) for j in jugadores])
    partida.empezar()
    repo = SQLAlchemyPartidaRepository(s)
    await repo.anadir([partida])
    await repo.guardar([partida])
    await s.flush()
    consulta = SQLAlchemyLoQueEsperaAlJugador(s)
    # Solo el hoyo del primero, sin validar
    await s.execute(
        text(
            "INSERT INTO tee_group_hole_scores (group_id, user_id, hole_number, round_id,"
            " competition_id, own_score, own_submitted, marker_submitted, created_at,"
            " updated_at) VALUES (:g, :u, 1, :r, :c, 4, true, false, now(), now())"
        ),
        {
            "g": str(partida.id),
            "u": str(jugadores[0].value),
            "r": str(franja.id.value),
            "c": str(competicion.id.value),
        },
    )

    for jugador in jugadores:
        (abierta,) = await consulta.partidas_abiertas(jugador, *VENTANA)
        dominio = partida.may_mark(jugador, jugadores[0])
        assert abierta.hoyos_por_validar is dominio, jugador
        assert abierta.mi_tarjeta is EstadoDeTarjeta.JUGANDO
    assert sum(partida.may_mark(j, jugadores[0]) for j in jugadores) == 1
    # Validado por su marcador, o sin apuntar por él: nada que validar
    for cambio in ("marker_submitted = true", "own_submitted = false, marker_submitted = false"):
        await s.execute(text(f"UPDATE tee_group_hole_scores SET {cambio}"))
        for jugador in jugadores:
            (abierta,) = await consulta.partidas_abiertas(jugador, *VENTANA)
            assert abierta.hoyos_por_validar is False, cambio


async def test_q12_zones_of_courses_in_one_light_query(db_session):
    """
    Q12. Given un campo con zona, uno sin ella y un id que no existe
    When: Se piden sus zonas
    Then: La de cada uno (None sin zona o sin campo), en una sola consulta que no lee
          barras ni hoyos
    """
    s = db_session
    org = await _persona(s)
    con_zona, sin_zona = await _campo(s, org), await _campo(s, org)
    await s.execute(
        text("UPDATE golf_courses SET timezone = 'Atlantic/Canary' WHERE id = :id"),
        {"id": str(con_zona.value)},
    )
    await s.commit()
    no_existe = GolfCourseId.generate()
    sentencias: list[str] = []

    def _cuenta(conn, cursor, statement, *args):
        sentencias.append(statement)

    event.listen(Engine, "before_cursor_execute", _cuenta)
    try:
        zonas = await CompetitionTimezoneFromCourse(GolfCourseRepository(s)).for_courses(
            [con_zona, sin_zona, no_existe]
        )
    finally:
        event.remove(Engine, "before_cursor_execute", _cuenta)

    assert zonas == {con_zona: "Atlantic/Canary", sin_zona: None, no_existe: None}
    assert len(sentencias) == 1
    assert "tees" not in sentencias[0] and "holes" not in sentencias[0]
