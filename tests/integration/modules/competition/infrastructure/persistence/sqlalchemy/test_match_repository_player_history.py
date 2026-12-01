"""
Tests de integración de `find_completed_for_player` (BE #128).

Esta consulta no se puede verificar de verdad en memoria: busca al jugador con
contención JSONB (`@>`) sobre dos columnas sin clave ajena, y ordena por la
fecha de la ronda, que vive en otra tabla. La implementación en memoria ordena
por `created_at` a falta de rondas, así que el orden real solo se comprueba
aquí, contra PostgreSQL.
"""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.hole_score import HoleScore
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_name import CompetitionName
from src.modules.competition.domain.value_objects.date_range import DateRange
from src.modules.competition.domain.value_objects.location import Location
from src.modules.competition.domain.value_objects.match_player import MatchPlayer
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.competition.infrastructure.persistence.sqlalchemy.competition_repository import (
    SQLAlchemyCompetitionRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.hole_score_repository import (
    SQLAlchemyHoleScoreRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.match_repository import (
    SQLAlchemyMatchRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.round_repository import (
    SQLAlchemyRoundRepository,
)
from src.modules.golf_course.domain.entities.golf_course import GolfCourse
from src.modules.golf_course.domain.entities.hole import Hole
from src.modules.golf_course.domain.entities.tee import Tee
from src.modules.golf_course.domain.value_objects.course_type import CourseType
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

pytestmark = [pytest.mark.integration]

BASE_DATE = date(2026, 6, 1)


async def _insert_user(db_session, user_id: UserId) -> None:
    """Fila mínima de usuario: las claves ajenas de competitions la exigen."""
    now = ahora_utc_sin_zona()
    await db_session.execute(
        text(
            "INSERT INTO users (id, first_name, last_name, email, password, "
            "created_at, updated_at, email_verified, failed_login_attempts, is_admin) "
            "VALUES (:id, :fn, :ln, :email, :pw, :ca, :ua, :ev, :fla, :ia)"
        ),
        {
            "id": str(user_id.value),
            "fn": "Test",
            "ln": "Player",
            "email": f"match-history-{user_id.value}@example.com",
            "pw": "$2b$04$placeholder",
            "ca": now,
            "ua": now,
            "ev": False,
            "fla": 0,
            "ia": False,
        },
    )


@pytest_asyncio.fixture
async def player_id(db_session) -> UserId:
    user_id = UserId.generate()
    await _insert_user(db_session, user_id)
    return user_id


@pytest_asyncio.fixture
async def rival_id(db_session) -> UserId:
    user_id = UserId.generate()
    await _insert_user(db_session, user_id)
    return user_id


@pytest_asyncio.fixture
async def golf_course_id(db_session, player_id) -> object:
    course = GolfCourse.create(
        name=f"History Club {uuid4().hex[:6]}",
        country_code=CountryCode("ES"),
        course_type=CourseType.STANDARD_18,
        creator_id=player_id,
        tees=[
            Tee(
                color=TeeColor.YELLOW,
                gender=Gender.MALE,
                identifier="Yellow",
                course_rating=70.0,
                slope_rating=125,
            ),
            Tee(
                color=TeeColor.WHITE,
                gender=Gender.MALE,
                identifier="White",
                course_rating=72.0,
                slope_rating=130,
            ),
        ],
        holes=[Hole(number=i, par=4, stroke_index=i) for i in range(1, 19)],
    )
    course.approve()
    await GolfCourseRepository(db_session).save(course)
    await db_session.commit()
    return course.id


async def _create_competition(db_session, creator_id) -> Competition:
    competition = Competition.create(
        id=CompetitionId(uuid4()),
        creator_id=creator_id,
        name=CompetitionName(f"History Cup {uuid4().hex[:6]}"),
        dates=DateRange(start_date=BASE_DATE, end_date=BASE_DATE + timedelta(days=5)),
        location=Location(main_country=CountryCode("ES")),
        play_mode=PlayMode.SCRATCH,
        team_1_name="Team A",
        team_2_name="Team B",
    )
    await SQLAlchemyCompetitionRepository(db_session).add(competition)
    await db_session.commit()
    return competition


async def _create_round(db_session, competition, golf_course_id, round_date: date) -> Round:
    round_ = Round.create(
        competition_id=competition.id,
        golf_course_id=golf_course_id,
        round_date=round_date,
        session_type=SessionType.MORNING,
        match_format=MatchFormat.SINGLES,
    )
    await SQLAlchemyRoundRepository(db_session).add(round_)
    await db_session.commit()
    return round_


def _player(user_id: UserId) -> MatchPlayer:
    return MatchPlayer(
        user_id=user_id,
        playing_handicap=10,
        tee_color=TeeColor.YELLOW,
        tee_gender=Gender.MALE,
        strokes_received=tuple(range(1, 11)),
        player_handicap=Decimal("10.0"),
    )


async def _create_match(
    db_session,
    round_: Round,
    team_a: list[UserId],
    team_b: list[UserId],
    *,
    completed: bool = True,
    match_number: int = 1,
) -> Match:
    match = Match.create(
        round_id=round_.id,
        match_number=match_number,
        team_a_players=[_player(uid) for uid in team_a],
        team_b_players=[_player(uid) for uid in team_b],
    )
    if completed:
        match.start()
        match.complete({"winner": "A", "score": "3&2"})

    await SQLAlchemyMatchRepository(db_session).add(match)
    await db_session.commit()
    return match


async def test_finds_a_completed_match_where_the_player_is_in_team_a(
    db_session, player_id, rival_id, golf_course_id
):
    competition = await _create_competition(db_session, player_id)
    round_ = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
    match = await _create_match(db_session, round_, [player_id], [rival_id])

    found = await SQLAlchemyMatchRepository(db_session).find_completed_for_player(player_id)

    assert [m.id for m in found] == [match.id]


async def test_finds_the_same_match_from_the_other_side_of_the_draw(
    db_session, player_id, rival_id, golf_course_id
):
    """Los jugadores viven en dos columnas JSONB distintas: hay que mirar en las dos."""
    competition = await _create_competition(db_session, player_id)
    round_ = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
    match = await _create_match(db_session, round_, [player_id], [rival_id])

    found = await SQLAlchemyMatchRepository(db_session).find_completed_for_player(rival_id)

    assert [m.id for m in found] == [match.id]


async def test_ignores_matches_the_player_did_not_play(
    db_session, player_id, rival_id, golf_course_id
):
    """La contención JSONB no puede colar partidos ajenos del mismo torneo."""
    outsider_id = UserId.generate()
    await _insert_user(db_session, outsider_id)
    competition = await _create_competition(db_session, player_id)
    round_ = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
    await _create_match(db_session, round_, [player_id], [rival_id])

    found = await SQLAlchemyMatchRepository(db_session).find_completed_for_player(outsider_id)

    assert found == []


async def test_ignores_matches_that_have_not_finished(
    db_session, player_id, rival_id, golf_course_id
):
    """Un partido a medias todavía no dice cómo quedó: no es historial."""
    competition = await _create_competition(db_session, player_id)
    round_ = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
    await _create_match(db_session, round_, [player_id], [rival_id], completed=False)

    found = await SQLAlchemyMatchRepository(db_session).find_completed_for_player(player_id)

    assert found == []


async def test_orders_by_round_date_most_recent_first(
    db_session, player_id, rival_id, golf_course_id
):
    """
    El orden sale de la fecha de la ronda, no de cuándo se creó la fila: los
    partidos se crean al planificar el torneo, en el orden que quiera el creador.
    """
    competition = await _create_competition(db_session, player_id)
    early_round = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
    late_round = await _create_round(
        db_session, competition, golf_course_id, BASE_DATE + timedelta(days=2)
    )
    # Se crea antes el de la ronda temprana, para que el orden por fecha no
    # coincida con el orden de inserción
    early_match = await _create_match(db_session, early_round, [player_id], [rival_id])
    late_match = await _create_match(db_session, late_round, [player_id], [rival_id])

    found = await SQLAlchemyMatchRepository(db_session).find_completed_for_player(player_id)

    assert [m.id for m in found] == [late_match.id, early_match.id]


async def test_limit_keeps_the_most_recent_ones(db_session, player_id, rival_id, golf_course_id):
    competition = await _create_competition(db_session, player_id)
    early_round = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
    late_round = await _create_round(
        db_session, competition, golf_course_id, BASE_DATE + timedelta(days=2)
    )
    await _create_match(db_session, early_round, [player_id], [rival_id])
    late_match = await _create_match(db_session, late_round, [player_id], [rival_id])

    found = await SQLAlchemyMatchRepository(db_session).find_completed_for_player(
        player_id, limit=1
    )

    assert [m.id for m in found] == [late_match.id]


async def test_m_the_player_scorecards_of_several_matches_in_one_read(
    db_session, player_id, rival_id, golf_course_id
):
    """Tabla del 22 oct 2026, M: la tarjeta del jugador en varios partidos, de una vez."""
    competition = await _create_competition(db_session, player_id)
    round_ = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
    uno = await _create_match(db_session, round_, [player_id], [rival_id], match_number=1)
    otro = await _create_match(db_session, round_, [player_id], [rival_id], match_number=2)
    fuera = await _create_match(db_session, round_, [player_id], [rival_id], match_number=3)
    repo = SQLAlchemyHoleScoreRepository(db_session)
    for match in (uno, otro, fuera):
        for user_id, team in ((player_id, "A"), (rival_id, "B")):
            for hole in (2, 1):
                score = HoleScore.create(
                    match_id=match.id,
                    hole_number=hole,
                    player_user_id=user_id,
                    team=team,
                    strokes_received=0,
                )
                score.set_own_score(4)
                await repo.add(score)
    await db_session.commit()

    leidos = await repo.find_by_matches_and_player([uno.id, otro.id], player_id)

    assert sorted((s.match_id == uno.id, s.hole_number) for s in leidos) == [
        (False, 1),
        (False, 2),
        (True, 1),
        (True, 2),
    ]
    assert {s.player_user_id for s in leidos} == {player_id}
    assert await repo.find_by_matches_and_player([], player_id) == []


class TestExistsWithPlayer:
    """
    `exists_with_player_in_unfinished_competition` (1 dic 2026, ADR-059): si un jugador
    sale en algún partido, en cualquiera de los dos bandos, de una competición que no ha
    terminado ni se ha cancelado. Borrar su cuenta dejaría un emparejamiento con un
    jugador que no existe, aunque aún no haya golpes.
    """

    async def test_a_scheduled_match_without_scores_counts_on_both_sides(
        self, db_session, player_id, rival_id, golf_course_id
    ):
        competition = await _create_competition(db_session, player_id)
        round_ = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
        await _create_match(db_session, round_, [player_id], [rival_id], completed=False)
        repo = SQLAlchemyMatchRepository(db_session)

        assert await repo.exists_with_player_in_unfinished_competition(player_id) is True
        assert await repo.exists_with_player_in_unfinished_competition(rival_id) is True

    async def test_a_player_in_no_match_does_not_count(
        self, db_session, player_id, rival_id, golf_course_id
    ):
        outsider_id = UserId.generate()
        await _insert_user(db_session, outsider_id)
        competition = await _create_competition(db_session, player_id)
        round_ = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
        await _create_match(db_session, round_, [player_id], [rival_id], completed=False)

        assert (
            await SQLAlchemyMatchRepository(
                db_session
            ).exists_with_player_in_unfinished_competition(outsider_id)
            is False
        )

    @pytest.mark.parametrize(
        ("estado", "cuenta"),
        [("ACTIVE", True), ("IN_PROGRESS", True), ("COMPLETED", False), ("CANCELLED", False)],
    )
    async def test_only_matches_of_unfinished_competitions_count(
        self, db_session, player_id, rival_id, golf_course_id, estado, cuenta
    ):
        """Emparejado en una competición cancelada o terminada: la cuenta se puede borrar."""
        competition = await _create_competition(db_session, player_id)
        round_ = await _create_round(db_session, competition, golf_course_id, BASE_DATE)
        await _create_match(db_session, round_, [player_id], [rival_id], completed=False)
        await db_session.execute(
            text("UPDATE competitions SET status = :s WHERE id = :id"),
            {"s": estado, "id": str(competition.id.value)},
        )
        await db_session.commit()

        repo = SQLAlchemyMatchRepository(db_session)

        assert await repo.exists_with_player_in_unfinished_competition(rival_id) is cuenta


class TestLockActivePlayers:
    """
    `lock_active_players` (1 dic 2026, ADR-059): bloquea (FOR KEY SHARE) a los jugadores de
    un emparejamiento y dice cuáles siguen existiendo y activos. Que el bloqueo choque con
    el FOR UPDATE del borrado de una cuenta lo garantiza Postgres (tabla de conflictos de
    bloqueos de fila); aquí se prueba qué devuelve y que el bloqueo se toma.
    """

    async def test_returns_only_existing_active_players(self, db_session, player_id, rival_id):
        borrado = UserId.generate()
        await db_session.execute(
            text("UPDATE users SET is_active = false WHERE id = :id"),
            {"id": str(rival_id.value)},
        )
        await db_session.commit()

        repo = SQLAlchemyMatchRepository(db_session)
        siguen = await repo.lock_active_players([player_id, rival_id, borrado])

        assert siguen == {player_id}

    async def test_takes_a_row_lock_until_the_end_of_the_transaction(self, db_session, player_id):
        repo = SQLAlchemyMatchRepository(db_session)
        await repo.lock_active_players([player_id])

        bloqueos = await db_session.execute(
            text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'transactionid' "
                "AND pid = pg_backend_pid()"
            )
        )
        # FOR KEY SHARE marca la fila con el id de la transacción: ya tiene uno
        assert bloqueos.scalar_one() >= 1
        await db_session.rollback()
