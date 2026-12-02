"""
Las preguntas del borrado de una cuenta, en memoria, como en SQL (1 y 2 dic 2026, ADR-059):
una inscripción no final o un emparejamiento cuentan solo en competiciones que no han
terminado ni se han cancelado, y dicen cuáles.
"""

from datetime import date
from uuid import uuid4

import pytest

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_name import CompetitionName
from src.modules.competition.domain.value_objects.date_range import DateRange
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.location import Location
from src.modules.competition.domain.value_objects.match_player import MatchPlayer
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.play_mode import PlayMode

pytestmark = pytest.mark.asyncio


def _competicion() -> Competition:
    return Competition.create(
        id=CompetitionId(uuid4()),
        creator_id=UserId.generate(),
        name=CompetitionName(f"Copa {uuid4().hex[:6]}"),
        dates=DateRange(start_date=date(2026, 6, 1), end_date=date(2026, 6, 3)),
        location=Location(main_country=CountryCode("ES")),
        play_mode=PlayMode.SCRATCH,
        team_1_name="A",
        team_2_name="B",
    )


def _termina(competition: Competition, como: str) -> None:
    if como == "CANCELLED":
        competition.cancel()
        return
    competition.activate()
    if como == "ACTIVE":
        return
    competition.close_enrollments()
    competition.start()
    if como == "COMPLETED":
        competition.complete()


def _jugador(user_id: UserId) -> MatchPlayer:
    return MatchPlayer.create(
        user_id=user_id,
        playing_handicap=0,
        tee_color=TeeColor.YELLOW,
        strokes_received=[],
        tee_gender=Gender.MALE,
    )


@pytest.mark.parametrize(
    ("estado", "cuenta"),
    [("ACTIVE", True), ("IN_PROGRESS", True), ("COMPLETED", False), ("CANCELLED", False)],
)
async def test_preguntar_por_la_inscripcion_segun_el_estado_cuenta_solo_las_vivas(estado, cuenta):
    """
    Given: Una inscripción aprobada en una competición en cada estado
    When: Se pregunta, en memoria, si cuenta para el borrado
    Then: Cuenta en las que siguen; no en las terminadas ni en las canceladas
    """
    uow = InMemoryUnitOfWork()
    competicion = _competicion()
    _termina(competicion, estado)
    jugador = UserId.generate()
    async with uow:
        await uow.competitions.add(competicion)
        await uow.enrollments.add(
            Enrollment.direct_enroll(
                id=EnrollmentId.generate(), competition_id=competicion.id, user_id=jugador
            )
        )

    esperado = [(competicion.id, EnrollmentStatus.APPROVED)] if cuenta else []
    assert await uow.enrollments.find_open_enrollments_in_unfinished_competitions(jugador) == (
        esperado
    )


@pytest.mark.parametrize(
    ("estado", "cuenta"),
    [("ACTIVE", True), ("IN_PROGRESS", True), ("COMPLETED", False), ("CANCELLED", False)],
)
async def test_preguntar_por_el_emparejamiento_segun_el_estado_cuenta_solo_los_vivos(
    estado, cuenta
):
    """
    Given: Un partido, con su ronda, en una competición en cada estado
    When: Se pregunta, en memoria, si el jugador está emparejado para el borrado
    Then: Cuenta en las que siguen; no en las terminadas ni en las canceladas
    """
    uow = InMemoryUnitOfWork()
    competicion = _competicion()
    _termina(competicion, estado)
    jugador, rival = UserId.generate(), UserId.generate()
    ronda = Round.create(
        competition_id=competicion.id,
        golf_course_id=GolfCourseId(uuid4()),
        round_date=date(2026, 6, 1),
        session_type=SessionType.MORNING,
        match_format=MatchFormat.SINGLES,
    )
    async with uow:
        await uow.competitions.add(competicion)
        await uow.rounds.add(ronda)
        await uow.matches.add(
            Match.create(
                round_id=ronda.id,
                match_number=1,
                team_a_players=[_jugador(jugador)],
                team_b_players=[_jugador(rival)],
            )
        )

    esperado = [competicion.id] if cuenta else []
    assert await uow.matches.find_unfinished_competitions_with_player(jugador) == esperado


async def test_preguntar_tras_deshacer_un_savepoint_mira_la_competicion_viva():
    """
    Given: Una inscripción en una competición que se termina dentro de un savepoint que
           se deshace
    When: Se pregunta después
    Then: Mira la competición viva del UoW (sigue en curso): cuenta
    """
    uow = InMemoryUnitOfWork()
    competicion = _competicion()
    _termina(competicion, "ACTIVE")
    jugador = UserId.generate()
    async with uow:
        await uow.competitions.add(competicion)
        await uow.enrollments.add(
            Enrollment.direct_enroll(
                id=EnrollmentId.generate(), competition_id=competicion.id, user_id=jugador
            )
        )
    with pytest.raises(RuntimeError):
        async with uow.savepoint():
            raise RuntimeError("deshacer")

    assert await uow.enrollments.find_open_enrollments_in_unfinished_competitions(jugador) == [
        (competicion.id, EnrollmentStatus.APPROVED)
    ]
