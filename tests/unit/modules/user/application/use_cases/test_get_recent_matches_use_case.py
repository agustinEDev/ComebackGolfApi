"""
Tests del historial de partidas de un jugador (BE #128).

El feed mete en una misma lista dos cosas que no se parecen: un partido de
torneo, que se juega por hoyos contra un rival y acaba en "3&2", y una partida
rápida libre, que se juega contra el par y acaba en "+18" o en puntos. Estos
tests fijan qué campos rellena cada una y, sobre todo, cuáles deja en None en
lugar de inventar una equivalencia.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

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
from src.modules.competition.domain.value_objects.team_assignment import TeamAssignment
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as InMemoryCompetitionUnitOfWork,
)
from src.modules.golf_course.domain.entities.golf_course import GolfCourse
from src.modules.golf_course.domain.entities.hole import Hole
from src.modules.golf_course.domain.entities.tee import Tee
from src.modules.golf_course.domain.value_objects.course_type import CourseType
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.golf_course.infrastructure.persistence.in_memory.in_memory_golf_course_unit_of_work import (
    InMemoryGolfCourseUnitOfWork,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.entities.quick_match_hole_score import QuickMatchHoleScore
from src.modules.quick_match.domain.value_objects.quick_match_hole_score_id import (
    QuickMatchHoleScoreId,
)
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.infrastructure.persistence.in_memory.in_memory_quick_match_unit_of_work import (
    InMemoryQuickMatchUnitOfWork,
)
from src.modules.user.application.use_cases.get_recent_matches_use_case import (
    GetRecentMatchesUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork as InMemoryUserUnitOfWork,
)
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.play_mode import PlayMode
from src.shared.domain.value_objects.scoring_format import ScoringFormat

HOLES = range(1, 19)


@pytest.fixture
def competition_uow():
    return InMemoryCompetitionUnitOfWork()


@pytest.fixture
def qm_uow():
    return InMemoryQuickMatchUnitOfWork()


@pytest.fixture
def golf_course_uow():
    return InMemoryGolfCourseUnitOfWork()


@pytest.fixture
def user_uow():
    return InMemoryUserUnitOfWork()


def unique_email(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:8]}@test.com"


async def create_user(user_uow, first_name: str, handicap: float | None = None):
    user = User.create(
        first_name=first_name,
        last_name="Player",
        email_str=unique_email(first_name.lower()),
        plain_password="SecureP@ssw0rd123",
    )
    if handicap is not None:
        user.update_handicap(handicap)
    async with user_uow:
        await user_uow.users.save(user)
    return user


async def create_golf_course(golf_course_uow, creator_id, name: str = "Test Golf Club"):
    """Campo de par 72: 18 hoyos de par 4, stroke index 1 a 18."""
    tees = [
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
    ]
    golf_course = GolfCourse.create(
        name=name,
        country_code=CountryCode("ES"),
        course_type=CourseType.STANDARD_18,
        creator_id=creator_id,
        tees=tees,
        holes=[Hole(number=i, par=4, stroke_index=i) for i in HOLES],
    )
    golf_course.approve()
    async with golf_course_uow:
        await golf_course_uow.golf_courses.save(golf_course)
    return golf_course


def _use_case(user_uow, competition_uow, qm_uow, golf_course_uow):
    return GetRecentMatchesUseCase(
        user_uow=user_uow,
        competition_uow=competition_uow,
        quick_match_uow=qm_uow,
        golf_course_uow=golf_course_uow,
    )


async def played_quick_match(
    qm_uow,
    golf_course,
    creator,
    *,
    scoring_format: ScoringFormat | None = ScoringFormat.MEDAL,
    match_format: MatchFormat | None = None,
    others=(),
    strokes_by_participant_index: dict[int, int] | None = None,
    strokes_per_hole: int = 4,
    holes_played: int = 18,
    scoring_participant_indexes: set[int] | None = None,
    creator_tee_color: TeeColor | None = None,
    creator_tee_gender: Gender | None = None,
    name: str | None = None,
    play_mode: PlayMode = PlayMode.HANDICAP,
    creator_custom_handicap: float | None = None,
    frozen_handicaps: dict | None = None,
    holes_by_participant_index: dict[int, range | list[int]] | None = None,
    score_by_hole_by_participant_index: dict[int, dict[int, int | None]] | None = None,
):
    """
    Una partida rápida terminada con la vuelta anotada.

    `strokes_by_participant_index` permite dar golpes distintos a cada
    participante por su posición en el roster (0 = creador); sin él todos
    firman los mismos. `holes_played` deja la vuelta a medias, que es como
    acaba un match play que se cierra antes del 18.
    `scoring_participant_indexes` limita quién tiene golpes anotados: en
    foursomes el bando entrega UNA bola, así que solo hay dos tarjetas.
    `holes_by_participant_index` da a alguien otros hoyos que `holes_played`:
    la ida frente a la vuelta, o una bola que falta en un hoyo.
    `score_by_hole_by_participant_index` cambia el golpe de hoyos sueltos (None
    es una raya).
    """
    match = QuickMatch.create(
        id=QuickMatchId.generate(),
        creator_id=creator.id,
        golf_course_id=golf_course.id,
        match_format=match_format,
        scoring_format=scoring_format,
        creator_tee_color=creator_tee_color,
        creator_tee_gender=creator_tee_gender,
        name=name,
        play_mode=play_mode,
    )
    for participant in others:
        match.add_participant(participant)
    if creator_custom_handicap is not None:
        match.set_participant_handicap(
            match.participants[0].participant_id, creator_custom_handicap
        )

    participant_ids = [p.participant_id for p in match.participants]
    match.start(scorer_ids=[participant_ids[0]])
    if frozen_handicaps is not None:
        match.freeze_handicaps(frozen_handicaps)
    match.complete()

    async with qm_uow:
        await qm_uow.quick_matches.add(match)
        for index, participant_id in enumerate(participant_ids):
            if scoring_participant_indexes is not None and index not in scoring_participant_indexes:
                continue
            strokes = (strokes_by_participant_index or {}).get(index, strokes_per_hole)
            holes = (holes_by_participant_index or {}).get(index, range(1, holes_played + 1))
            for hole_number in holes:
                por_hoyo = (score_by_hole_by_participant_index or {}).get(index, {})
                await qm_uow.quick_match_hole_scores.add(
                    QuickMatchHoleScore(
                        id=QuickMatchHoleScoreId.generate(),
                        quick_match_id=match.id,
                        hole_number=hole_number,
                        participant_id=participant_id,
                        score=por_hoyo.get(hole_number, strokes),
                        recorded_by_participant_id=participant_ids[0],
                    )
                )
        await qm_uow.commit()

    return match


async def played_competition_match(
    competition_uow,
    golf_course,
    *,
    team_a_user_ids,
    team_b_user_ids,
    round_date: date,
    result: dict,
    match_format: MatchFormat = MatchFormat.SINGLES,
    own_scores_by_user_id: dict | None = None,
    play_mode: PlayMode = PlayMode.SCRATCH,
    tee_color: TeeColor = TeeColor.YELLOW,
    player_handicaps: dict | None = None,
    row_strokes_received: int = 0,
    match_handicaps: dict | None = None,
):
    """
    Un partido de torneo terminado, con su ronda y su competición.

    `own_scores_by_user_id` siembra la tarjeta de cada jugador —un golpe por
    hoyo, empezando por el 1—. Sin ella el partido guarda quién ganó pero no
    cómo jugó nadie, que es justo lo que hace falta para mirar los puntos.
    """
    creator_id = team_a_user_ids[0]
    competition = Competition.create(
        id=CompetitionId(uuid4()),
        creator_id=creator_id,
        name=CompetitionName("Ryder Cup Test"),
        dates=DateRange(start_date=round_date, end_date=round_date + timedelta(days=2)),
        location=Location(main_country=CountryCode("ES")),
        play_mode=play_mode,
        team_1_name="Team A",
        team_2_name="Team B",
        team_assignment=TeamAssignment.MANUAL,
    )
    round_ = Round.create(
        competition_id=competition.id,
        golf_course_id=golf_course.id,
        round_date=round_date,
        session_type=SessionType.MORNING,
        match_format=match_format,
    )

    def player(user_id):
        indice = (player_handicaps or {}).get(user_id)
        return MatchPlayer(
            user_id=user_id,
            playing_handicap=(match_handicaps or {}).get(user_id, 10),
            tee_color=tee_color,
            tee_gender=Gender.MALE,
            strokes_received=tuple(range(1, 11)),
            player_handicap=None if indice is None else Decimal(str(indice)),
        )

    match = Match.create(
        round_id=round_.id,
        match_number=1,
        team_a_players=[player(uid) for uid in team_a_user_ids],
        team_b_players=[player(uid) for uid in team_b_user_ids],
    )
    match.start()
    match.complete(result)

    hole_scores = []
    for user_id, own_scores in (own_scores_by_user_id or {}).items():
        team = "A" if user_id in team_a_user_ids else "B"
        for hole_number, own_score in enumerate(own_scores, start=1):
            hole_score = HoleScore.create(
                match_id=match.id,
                hole_number=hole_number,
                player_user_id=user_id,
                team=team,
                strokes_received=row_strokes_received,
            )
            hole_score.set_own_score(own_score)
            hole_scores.append(hole_score)

    async with competition_uow:
        await competition_uow.competitions.add(competition)
        await competition_uow.rounds.add(round_)
        await competition_uow.matches.add(match)
        if hole_scores:
            await competition_uow.hole_scores.add_many(hole_scores)
        await competition_uow.commit()

    return match


@pytest.mark.asyncio
class TestEmptyHistory:
    """Una cuenta sin historial devuelve una lista vacía, no un error."""

    async def test_new_account_has_no_matches(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        user = await create_user(user_uow, "Empty")

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)

        assert feed.matches == []


@pytest.mark.asyncio
class TestFreePlayQuickMatch:
    """Partido libre: se juega contra el par, no contra un rival."""

    async def test_medal_reports_net_strokes_against_par(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Par 72, jugador scratch, 5 golpes por hoyo: +18, no los 90 brutos."""
        user = await create_user(user_uow, "Medal", handicap=0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(qm_uow, course, user, strokes_per_hole=5)

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)

        entry = feed.matches[0]
        assert entry.score == "+18"
        assert entry.scoring_format == "MEDAL"
        assert entry.match_format is None
        # Los puntos se calculan en cualquier formato: son la unica cifra que
        # compara vueltas entre si, porque 36 es jugar a tu handicap. Un
        # scratch con bogey en cada hoyo firma 18
        assert entry.stableford_points == 18
        assert entry.total_strokes == 90
        assert entry.holes_played == 18

    async def test_stableford_reports_points(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Scratch en par 72 firmando el par: 2 puntos por hoyo, 36 en total."""
        user = await create_user(user_uow, "Stable", handicap=0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow, course, user, scoring_format=ScoringFormat.STABLEFORD, strokes_per_hole=4
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)

        entry = feed.matches[0]
        assert entry.stableford_points == 36
        assert entry.score == "36 pts"

    async def test_has_no_match_play_result(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """WON/LOST es de match play: en partido libre no hay a quién ganarle."""
        user = await create_user(user_uow, "NoResult", handicap=0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(qm_uow, course, user)

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)

        assert feed.matches[0].result is None

    async def test_the_others_are_rivals_not_partners(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Sin bandos, la clasificación es individual: nadie es compañero."""
        user = await create_user(user_uow, "Solo", handicap=0)
        rival = await create_user(user_uow, "Rival", handicap=0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow, course, user, others=[QuickMatchParticipant.for_user(rival.id)]
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)

        assert feed.matches[0].partners == []
        assert feed.matches[0].opponents == ["Rival Player"]

    async def test_a_guest_shows_the_name_typed_in_the_match(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """El invitado no tiene perfil: su nombre vive dentro de la partida."""
        user = await create_user(user_uow, "Host", handicap=0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow,
            course,
            user,
            others=[QuickMatchParticipant.for_guest("Seve", "Ballesteros", handicap=0)],
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)

        assert feed.matches[0].opponents == ["Seve Ballesteros"]

    async def test_reports_the_golf_course_played(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        user = await create_user(user_uow, "Course", handicap=0)
        course = await create_golf_course(golf_course_uow, user.id, name="Valderrama")
        await played_quick_match(qm_uow, course, user)

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)

        assert feed.matches[0].golf_course_name == "Valderrama"
        assert feed.matches[0].golf_course_id == str(course.id.value)


@pytest.mark.asyncio
class TestTeamQuickMatch:
    """Partida rápida por equipos: sí se juega por hoyos contra un rival."""

    async def test_winner_gets_won_and_the_loser_the_same_score(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        SINGLES, el creador firma 4 y el rival 5 en los 18 hoyos: los gana todos.
        Se decidió en el 10 con 10 arriba y quedando 8: "10&8" para los dos,
        aunque se anotaran los 18 (Agustín, 25 oct 2026; antes era "18UP").
        """
        winner = await create_user(user_uow, "Winner", handicap=0)
        loser = await create_user(user_uow, "Loser", handicap=0)
        course = await create_golf_course(golf_course_uow, winner.id)
        await played_quick_match(
            qm_uow,
            course,
            winner,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(loser.id)],
            strokes_by_participant_index={0: 4, 1: 5},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        won = (await use_case.execute(winner.id)).matches[0]
        lost = (await use_case.execute(loser.id)).matches[0]

        assert won.result == "WON"
        assert lost.result == "LOST"
        assert won.score == lost.score == "10&8"

    async def test_a_foursomes_match_is_decided_with_one_ball_per_side(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        FOURSOMES: el bando juega UNA bola, así que solo hay dos tarjetas. El
        historial exigía las cuatro —una copia a mano de la regla que el detalle
        de la partida ya había arreglado— y dejaba TODAS las partidas de este
        formato sin resultado, mientras la partida abierta sí las puntuaba.
        """
        creator = await create_user(user_uow, "Foursomes", handicap=0)
        partner = await create_user(user_uow, "Partner", handicap=0)
        rival_one = await create_user(user_uow, "RivalOne", handicap=0)
        rival_two = await create_user(user_uow, "RivalTwo", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURSOMES,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            # Una bola por bando: la del creador y la del primer rival.
            scoring_participant_indexes={0, 2},
            strokes_by_participant_index={0: 4, 2: 5},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        won = (await use_case.execute(creator.id)).matches[0]
        lost = (await use_case.execute(rival_one.id)).matches[0]

        assert won.result == "WON"
        assert lost.result == "LOST"
        assert won.score == lost.score == "10&8"

    async def test_the_partner_ball_counts_for_the_side_in_the_history(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """La bola del bando la anota cualquiera de los dos: aquí, el compañero."""
        creator = await create_user(user_uow, "Silent", handicap=0)
        partner = await create_user(user_uow, "Striker", handicap=0)
        rival_one = await create_user(user_uow, "RivalA", handicap=0)
        rival_two = await create_user(user_uow, "RivalB", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURSOMES,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            scoring_participant_indexes={1, 3},
            strokes_by_participant_index={1: 4, 3: 5},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        assert (await use_case.execute(creator.id)).matches[0].result == "WON"

    async def test_both_partners_see_the_side_strokes_in_foursomes(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        En foursomes no hay vuelta propia —la pareja juega una bola— pero sí los
        golpes del bando, y los mismos para los dos. Leyendo solo lo anotado a
        nombre de cada uno, el que llevaba la fila salía con una vuelta entera y
        su compañero sin nada, en el mismo partido.
        """
        creator = await create_user(user_uow, "Holder", handicap=0)
        partner = await create_user(user_uow, "Mate", handicap=0)
        rival_one = await create_user(user_uow, "Rival", handicap=0)
        rival_two = await create_user(user_uow, "Guest", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURSOMES,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            scoring_participant_indexes={0, 2},
            strokes_by_participant_index={0: 4, 2: 5},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        holder = (await use_case.execute(creator.id)).matches[0]
        mate = (await use_case.execute(partner.id)).matches[0]

        assert holder.total_strokes == mate.total_strokes == 72
        assert holder.holes_played == mate.holes_played == 18
        # Sin vuelta propia: los puntos Stableford medirían una que no existe.
        assert holder.stableford_points is None
        assert mate.stableford_points is None

    async def test_a_picked_up_hole_counts_in_the_side_strokes(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Given un foursomes en el que el bando recogio la bola en todos los hoyos
        When se lee el historial
        Then el bando suma su doble bogey por hoyo, y los 18 cuentan

        Un hoyo recogido esta JUGADO —el resultado del partido lo cuenta como
        cualquier otro—, asi que dejarlo fuera del total daba unos golpes de
        menos hoyos de los que el propio partido dice que se jugaron. El campo
        de pruebas es todo par 4 y nadie recibe golpes, asi que cada raya vale 6.
        """
        creator = await create_user(user_uow, "Picked", handicap=0)
        partner = await create_user(user_uow, "Up", handicap=0)
        rival_one = await create_user(user_uow, "Foe", handicap=0)
        rival_two = await create_user(user_uow, "Mate", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURSOMES,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            scoring_participant_indexes={0, 2},
            strokes_by_participant_index={0: None, 2: 5},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        holder = (await use_case.execute(creator.id)).matches[0]
        mate = (await use_case.execute(partner.id)).matches[0]

        assert holder.total_strokes == mate.total_strokes == 18 * 6
        assert holder.holes_played == mate.holes_played == 18

    async def test_a_picked_up_hole_of_the_side_adds_the_strokes_of_the_side(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Given un foursomes en el que el bando que recibe un golpe por hoyo
            recogio en todos
        When se lee el historial
        Then cada raya vale `par + 2 + 1`: el doble bogey neto con los golpes
            del bando, que comparten bola y reparto

        «Siempre una raya es par + golpes recibidos + 2» (Agustin, 23 oct 2026).
        Con 36 los dos y 0 los rivales, el 50 % del foursomes sobre la
        diferencia de promedios deja 18: un golpe en cada hoyo.
        """
        creator = await create_user(user_uow, "Picked", handicap=36)
        partner = await create_user(user_uow, "Up", handicap=36)
        rival_one = await create_user(user_uow, "Foe", handicap=0)
        rival_two = await create_user(user_uow, "Mate", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURSOMES,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            scoring_participant_indexes={0, 2},
            strokes_by_participant_index={0: None, 2: 5},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        holder = (await use_case.execute(creator.id)).matches[0]
        mate = (await use_case.execute(partner.id)).matches[0]
        rival = (await use_case.execute(rival_one.id)).matches[0]

        assert holder.total_strokes == mate.total_strokes == 18 * 7
        assert rival.total_strokes == 18 * 5

    async def test_a_number_beats_a_picked_up_hole_in_the_side_strokes(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Given un hoyo del bando con raya en una fila y golpes en la otra
        When se suman los golpes del bando
        Then manda el numero

        Es con el numero con el que `_best_ball` adjudica el hoyo, asi que
        contar aqui la raya dejaria unos golpes que no explican el resultado.
        """
        creator = await create_user(user_uow, "Dash", handicap=0)
        partner = await create_user(user_uow, "Number", handicap=0)
        rival_one = await create_user(user_uow, "Rival", handicap=0)
        rival_two = await create_user(user_uow, "Other", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURSOMES,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            scoring_participant_indexes={0, 1, 2},
            strokes_by_participant_index={0: None, 1: 4, 2: 6},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        holder = (await use_case.execute(creator.id)).matches[0]

        assert holder.total_strokes == 18 * 4

    async def test_the_side_strokes_never_add_both_partners(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Comparten bola: sumar las dos filas doblaría la vuelta del bando. Y con
        dos que no coinciden se toma la misma que decide el hoyo —la menor—, o
        la partida saldría con unos golpes que no explican su resultado.
        """
        creator = await create_user(user_uow, "Both", handicap=0)
        partner = await create_user(user_uow, "Twice", handicap=0)
        rival_one = await create_user(user_uow, "Other", handicap=0)
        rival_two = await create_user(user_uow, "More", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURSOMES,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            # Los dos del bando A con fila y sin coincidir, como dejaría un
            # cliente antiguo: 5 a nombre del creador, 4 a nombre del compañero.
            scoring_participant_indexes={0, 1, 2},
            strokes_by_participant_index={0: 5, 1: 4, 2: 6},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        entry = (await use_case.execute(creator.id)).matches[0]
        # 4 por hoyo, no 9 (las dos sumadas) ni 5 (la del primero del bando).
        assert entry.total_strokes == 72
        # Y esos golpes son los que ganaron el partido.
        assert entry.result == "WON"

    async def test_fourball_still_needs_every_ball_in_the_history(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        FOURBALL juega dos bolas por bando y la mejor puede cambiar con la que
        falte: un hoyo a medias sigue sin poder adjudicarse.
        """
        creator = await create_user(user_uow, "Fourball", handicap=0)
        partner = await create_user(user_uow, "Mate", handicap=0)
        rival_one = await create_user(user_uow, "Opp1", handicap=0)
        rival_two = await create_user(user_uow, "Opp2", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURBALL,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            scoring_participant_indexes={0, 2},
            strokes_by_participant_index={0: 4, 2: 5},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        entry = (await use_case.execute(creator.id)).matches[0]
        # Sin un solo hoyo adjudicable, sin terminar: como en Actividad (24 oct)
        assert entry.result == "UNFINISHED"
        assert entry.score is None

    async def test_a_match_closed_early_reports_the_holes_that_were_left(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Diez hoyos anotados y ganados todos: 10 de ventaja con 8 por jugar. Eso
        se escribe "10&8", la notación de un match play que no llega al 18.
        """
        winner = await create_user(user_uow, "Early", handicap=0)
        loser = await create_user(user_uow, "Late", handicap=0)
        course = await create_golf_course(golf_course_uow, winner.id)
        await played_quick_match(
            qm_uow,
            course,
            winner,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(loser.id)],
            strokes_by_participant_index={0: 4, 1: 5},
            holes_played=10,
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            winner.id
        )

        assert feed.matches[0].score == "10&8"
        assert feed.matches[0].result == "WON"

    async def test_all_holes_halved_ends_as_halved(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Nunca se decide: el resultado es la ventaja real (ninguna), no un "N&M"."""
        one = await create_user(user_uow, "One", handicap=0)
        two = await create_user(user_uow, "Two", handicap=0)
        course = await create_golf_course(golf_course_uow, one.id)
        await played_quick_match(
            qm_uow,
            course,
            one,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(two.id)],
            strokes_per_hole=4,
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(one.id)

        assert feed.matches[0].result == "HALVED"
        assert feed.matches[0].score == "AS"

    async def test_the_rival_is_an_opponent(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        one = await create_user(user_uow, "One", handicap=0)
        two = await create_user(user_uow, "Two", handicap=0)
        course = await create_golf_course(golf_course_uow, one.id)
        await played_quick_match(
            qm_uow,
            course,
            one,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(two.id)],
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(one.id)

        assert feed.matches[0].opponents == ["Two Player"]
        assert feed.matches[0].partners == []


@pytest.mark.asyncio
class TestUnfinishedQuickMatch:
    """
    Un match play que no cuenta sale «sin terminar» y sin tanteo (Agustín, 24 oct
    2026). El historial decía «Ganado · 6UP» donde la partida y Actividad dicen
    «Sin terminar»: no aplicaba `match_play_counts`. Cuenta si se decidió antes
    de tiempo, o si los dos bandos entregaron los mismos hoyos, 9 o más.

        #    caso                                              | result      | score
        -----|-------------------------------------------------|-------------|-------
        H1   fourball de 6 hoyos sin decidir                   | UNFINISHED  | nulo
        H2   cada bando con hoyos distintos (ida / vuelta)     | UNFINISHED  | nulo
        H3   fourball al que le falta una bola en un hoyo      | UNFINISHED  | nulo
        H4   decidido antes de tiempo (10&8)                   | WON         | «10&8»  (arriba)
        H4b  decidido 10&8 y un bando siguió hasta el 14       | WON         | «10&8»
        H5   18 hoyos completos, decidido en el 10             | WON / LOST  | «10&8»  (arriba)
        H6   los dos bandos con los mismos 9 hoyos             | cuenta      | el suyo
        H7   foursomes con 9 hoyos los dos bandos              | cuenta      | el suyo
        H8   match play sin ningún hoyo anotado                | UNFINISHED  | nulo
        H9   partido de torneo                                 | sin cambios (TestCompetitionMatch)
        H10  medal o stableford                                | sin cambios (TestFreePlayQuickMatch)
        H11  la misma partida vista por los dos bandos         | UNFINISHED los dos
        H12  foursomes de 6 hoyos                              | UNFINISHED  | nulo
        H13  contra un invitado, 6 hoyos                       | UNFINISHED  | nulo
        H14  una raya en uno de 9 hoyos iguales                | cuenta      | el suyo
        H15  fourball decidido; después falta una bola         | WON         | «10&8»
        H16  campo borrado, 6 hoyos                            | UNFINISHED  | nulo
        D8   fourball que falta una bola en el 4, y gana todo  | UNFINISHED  | nulo
    """

    async def _fourball(self, user_uow, golf_course_uow, qm_uow, **kwargs):
        creator = await create_user(user_uow, "Fourball", handicap=0)
        partner = await create_user(user_uow, "Mate", handicap=0)
        rival_one = await create_user(user_uow, "Opp1", handicap=0)
        rival_two = await create_user(user_uow, "Opp2", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURBALL,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            **kwargs,
        )
        return creator, rival_one

    async def test_h1_h11_a_six_hole_fourball_is_unfinished_for_both_sides(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Seis hoyos ganados por A: «6UP» en la partida abierta, pero no cuenta."""
        creator, rival = await self._fourball(
            user_uow,
            golf_course_uow,
            qm_uow,
            holes_played=6,
            strokes_by_participant_index={0: 4, 1: 4, 2: 5, 3: 5},
        )
        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        mine = (await use_case.execute(creator.id)).matches[0]
        theirs = (await use_case.execute(rival.id)).matches[0]

        assert (mine.result, mine.score) == ("UNFINISHED", None)
        assert (theirs.result, theirs.score) == ("UNFINISHED", None)

    async def test_h2_each_side_with_different_holes_is_unfinished(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """La ida de uno frente a la vuelta del otro: ningún hoyo se adjudica."""
        one = await create_user(user_uow, "Front", handicap=0)
        two = await create_user(user_uow, "Back", handicap=0)
        course = await create_golf_course(golf_course_uow, one.id)
        await played_quick_match(
            qm_uow,
            course,
            one,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(two.id)],
            holes_by_participant_index={0: range(1, 10), 1: range(10, 19)},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(one.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("UNFINISHED", None)

    async def test_h3_a_fourball_missing_one_ball_is_unfinished(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        A gana el hoyo 1 y empata los demás, y al compañero le falta el hoyo 5:
        el bando A entrega 17 hoyos y el B 18, no los mismos. Sería un 1UP sin
        decidir: no cuenta, ni como victoria ni como empate.
        """
        creator, _ = await self._fourball(
            user_uow,
            golf_course_uow,
            qm_uow,
            holes_by_participant_index={1: [h for h in range(1, 19) if h != 5]},
            score_by_hole_by_participant_index={0: {1: 3}},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(creator.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("UNFINISHED", None)

    async def test_h4b_decided_early_counts_even_if_one_side_kept_scoring(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Decidido 10&8 en el 10, pero el ganador siguió anotando hasta el 14: los
        bandos no entregan los mismos hoyos, y aun así cuenta por decidido.
        """
        winner = await create_user(user_uow, "Kept", handicap=0)
        loser = await create_user(user_uow, "Stopped", handicap=0)
        course = await create_golf_course(golf_course_uow, winner.id)
        await played_quick_match(
            qm_uow,
            course,
            winner,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(loser.id)],
            strokes_by_participant_index={0: 4, 1: 5},
            holes_by_participant_index={0: range(1, 15), 1: range(1, 11)},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(winner.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("WON", "10&8")

    async def test_h6_nine_holes_for_both_sides_count(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Los mismos 9 hoyos los dos y todos empatados: cuenta, «AS»."""
        one = await create_user(user_uow, "Nine", handicap=0)
        two = await create_user(user_uow, "Holes", handicap=0)
        course = await create_golf_course(golf_course_uow, one.id)
        await played_quick_match(
            qm_uow,
            course,
            one,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(two.id)],
            holes_played=9,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(one.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("HALVED", "AS")

    async def test_h6_eight_holes_for_both_sides_do_not_count(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """El borde: con 8 hoyos iguales y sin decidir, aún no cuenta."""
        one = await create_user(user_uow, "Eight", handicap=0)
        two = await create_user(user_uow, "Holes", handicap=0)
        course = await create_golf_course(golf_course_uow, one.id)
        await played_quick_match(
            qm_uow,
            course,
            one,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(two.id)],
            holes_played=8,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(one.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("UNFINISHED", None)

    async def test_h7_a_nine_hole_foursomes_counts(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Foursomes: una bola por bando, a nombre de uno; 9 hoyos los dos."""
        creator = await create_user(user_uow, "Four", handicap=0)
        partner = await create_user(user_uow, "Somes", handicap=0)
        rival_one = await create_user(user_uow, "Opp1", handicap=0)
        rival_two = await create_user(user_uow, "Opp2", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURSOMES,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            scoring_participant_indexes={0, 2},
            holes_played=9,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(creator.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("HALVED", "AS")

    async def test_h8_a_match_play_without_any_hole_is_unfinished(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        one = await create_user(user_uow, "Empty", handicap=0)
        two = await create_user(user_uow, "Card", handicap=0)
        course = await create_golf_course(golf_course_uow, one.id)
        await played_quick_match(
            qm_uow,
            course,
            one,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(two.id)],
            holes_played=0,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(one.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("UNFINISHED", None)

    async def test_h12_a_six_hole_foursomes_is_unfinished(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        creator = await create_user(user_uow, "Four", handicap=0)
        partner = await create_user(user_uow, "Somes", handicap=0)
        rival_one = await create_user(user_uow, "Opp1", handicap=0)
        rival_two = await create_user(user_uow, "Opp2", handicap=0)
        course = await create_golf_course(golf_course_uow, creator.id)
        await played_quick_match(
            qm_uow,
            course,
            creator,
            scoring_format=None,
            match_format=MatchFormat.FOURSOMES,
            others=[
                QuickMatchParticipant.for_user(partner.id, team="A"),
                QuickMatchParticipant.for_user(rival_one.id, team="B"),
                QuickMatchParticipant.for_user(rival_two.id, team="B"),
            ],
            scoring_participant_indexes={0, 2},
            strokes_by_participant_index={0: 4, 2: 5},
            holes_played=6,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(creator.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("UNFINISHED", None)

    async def test_h13_against_a_guest_six_holes_is_unfinished(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        one = await create_user(user_uow, "Host", handicap=0)
        course = await create_golf_course(golf_course_uow, one.id)
        await played_quick_match(
            qm_uow,
            course,
            one,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_guest("Seve", "Ballesteros", handicap=0)],
            strokes_by_participant_index={0: 4, 1: 5},
            holes_played=6,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(one.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("UNFINISHED", None)

    async def test_h14_a_raya_is_a_handed_in_hole(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Nueve hoyos los dos, todos empatados menos el 3, donde el creador hace
        raya: la raya es un hoyo entregado, así que cuenta, y lo pierde.
        """
        one = await create_user(user_uow, "Raya", handicap=0)
        two = await create_user(user_uow, "Steady", handicap=0)
        course = await create_golf_course(golf_course_uow, one.id)
        await played_quick_match(
            qm_uow,
            course,
            one,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(two.id)],
            holes_played=9,
            score_by_hole_by_participant_index={0: {3: None}},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(one.id)
        ).matches[0]

        assert entry.result == "LOST"
        assert entry.score is not None

    async def test_h15_a_decided_fourball_counts_even_if_a_ball_goes_missing_later(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        A gana los diez primeros con las cuatro bolas (10&8) y luego el
        compañero deja de anotar mientras los demás siguen hasta el 14.
        """
        creator, _ = await self._fourball(
            user_uow,
            golf_course_uow,
            qm_uow,
            holes_played=14,
            strokes_by_participant_index={0: 4, 1: 4, 2: 5, 3: 5},
            holes_by_participant_index={1: range(1, 11)},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(creator.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("WON", "10&8")

    async def test_d8_a_ball_missing_before_the_decision_is_unfinished(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        A gana todos los hoyos, pero al companero le falta el 4 (Agustin, 25 oct
        2026): en el orden de los hoyos no hay decision, y el bando A entrega 17
        hoyos y el B 18. Contando sin orden salia «Ganado · 17&1».
        """
        creator, _ = await self._fourball(
            user_uow,
            golf_course_uow,
            qm_uow,
            strokes_by_participant_index={0: 4, 1: 4, 2: 5, 3: 5},
            holes_by_participant_index={1: [h for h in range(1, 19) if h != 4]},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(creator.id)
        ).matches[0]

        assert (entry.result, entry.score) == ("UNFINISHED", None)

    async def test_h16_with_the_course_deleted_it_is_still_judged(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Sin el campo no hay reparto de golpes, pero los hoyos entregados no
        dependen de él: se juzga igual (Agustín, 25 oct 2026). «Partidas
        juntos», en cambio, no juzga sin campo.
        """
        one = await create_user(user_uow, "Gone", handicap=0)
        two = await create_user(user_uow, "Course", handicap=0)
        course = await create_golf_course(golf_course_uow, one.id)
        await played_quick_match(
            qm_uow,
            course,
            one,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(two.id)],
            strokes_by_participant_index={0: 4, 1: 5},
            holes_played=6,
        )

        # Otro almacén de campos, vacío: el campo de la partida ya no está
        entry = (
            await _use_case(
                user_uow, competition_uow, qm_uow, InMemoryGolfCourseUnitOfWork()
            ).execute(one.id)
        ).matches[0]

        assert entry.golf_course_name is None
        assert (entry.result, entry.score) == ("UNFINISHED", None)


@pytest.mark.asyncio
class TestCompetitionMatch:
    """Partido de torneo: fecha, campo y nombre del torneo salen de la ronda."""

    async def test_reports_tournament_date_and_result_from_the_player_side(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        player = await create_user(user_uow, "Home")
        rival = await create_user(user_uow, "Away")
        course = await create_golf_course(golf_course_uow, player.id, name="Real Club")
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "B", "score": "3&2"},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        home = (await use_case.execute(player.id)).matches[0]
        away = (await use_case.execute(rival.id)).matches[0]

        assert home.date == date(2026, 6, 1)
        # H5: el de torneo no lleva instante; su día ya es el de la ronda
        assert home.played_at is None
        assert home.tournament_name == "Ryder Cup Test"
        assert home.golf_course_name == "Real Club"
        assert home.match_format == "SINGLES"
        assert home.score == "3&2"
        assert home.result == "LOST"
        assert away.result == "WON"

    async def test_has_no_scoring_format(self, user_uow, competition_uow, qm_uow, golf_course_uow):
        """MEDAL/STABLEFORD es el eje de las partidas rápidas; aquí no aplica."""
        player = await create_user(user_uow, "Home")
        rival = await create_user(user_uow, "Away")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "A", "score": "2UP"},
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert feed.matches[0].scoring_format is None
        assert feed.matches[0].stableford_points is None

    async def test_a_scored_tournament_card_carries_its_stableford_points(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Con tarjeta anotada sí hay puntos: nueve pares en un campo de par 4 son
        18 puntos. Fija el caso normal contra el que se recorta FOURSOMES.
        """
        player = await create_user(user_uow, "Home")
        rival = await create_user(user_uow, "Away")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "A", "score": "2UP"},
            own_scores_by_user_id={player.id: [4] * 9},
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert feed.matches[0].stableford_points == 18
        assert feed.matches[0].total_strokes == 36
        assert feed.matches[0].holes_played == 9

    async def test_a_foursomes_card_has_no_stableford_points(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        La pareja juega UNA bola, así que la tarjeta no es la vuelta de ninguno
        de los dos y no lleva puntos —los golpes del bando sí se enseñan—. La
        regla ya estaba en la partida rápida y el torneo se la había saltado:
        el mismo partido salía con 18 puntos para cada compañero.
        """
        player = await create_user(user_uow, "Home")
        partner = await create_user(user_uow, "Partner")
        rival_one = await create_user(user_uow, "Rivalone")
        rival_two = await create_user(user_uow, "Rivaltwo")
        course = await create_golf_course(golf_course_uow, player.id)
        # La bola del bando se guarda igual a nombre de los dos compañeros
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id, partner.id],
            team_b_user_ids=[rival_one.id, rival_two.id],
            round_date=date(2026, 6, 1),
            result={"winner": "A", "score": "2UP"},
            match_format=MatchFormat.FOURSOMES,
            own_scores_by_user_id={player.id: [4] * 9, partner.id: [4] * 9},
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        scorer = (await use_case.execute(player.id)).matches[0]
        companion = (await use_case.execute(partner.id)).matches[0]

        assert scorer.stableford_points is None
        assert companion.stableford_points is None
        # Los golpes del bando sí, y los mismos para los dos
        assert scorer.total_strokes == companion.total_strokes == 36
        assert scorer.holes_played == companion.holes_played == 9
        assert scorer.score == companion.score == "2UP"

    async def test_a_foursomes_raya_counts_the_same_for_both_partners(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Given un foursomes de torneo de compañeros con índices muy distintos que
            recogen en el hoyo 1, donde el bando recibe un golpe en el partido
        When se lee el historial de cada uno
        Then los dos suman la raya con los golpes del BANDO (`par + 2 + 1`), y
            no cada uno con su hándicap: juegan la misma bola

        Hallazgo del revisor (23 oct 2026): con el hándicap de cada uno, la
        misma bola daba dos totales distintos.
        """
        player = await create_user(user_uow, "Alto")
        partner = await create_user(user_uow, "Bajo")
        rival_one = await create_user(user_uow, "Rivalone")
        rival_two = await create_user(user_uow, "Rivaltwo")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id, partner.id],
            team_b_user_ids=[rival_one.id, rival_two.id],
            round_date=date(2026, 6, 1),
            result={"winner": "A", "score": "2UP"},
            match_format=MatchFormat.FOURSOMES,
            own_scores_by_user_id={player.id: [None] + [4] * 8, partner.id: [None] + [4] * 8},
            play_mode=PlayMode.HANDICAP,
            player_handicaps={player.id: 36.0, partner.id: 0.0},
            row_strokes_received=1,
        )

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        alto = (await use_case.execute(player.id)).matches[0]
        bajo = (await use_case.execute(partner.id)).matches[0]

        assert alto.total_strokes == bajo.total_strokes == 7 + 8 * 4

    async def test_separates_partners_from_opponents_in_fourball(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        player = await create_user(user_uow, "Home")
        partner = await create_user(user_uow, "Partner")
        rival_one = await create_user(user_uow, "Rivalone")
        rival_two = await create_user(user_uow, "Rivaltwo")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id, partner.id],
            team_b_user_ids=[rival_one.id, rival_two.id],
            round_date=date(2026, 6, 1),
            result={"winner": "A", "score": "2UP"},
            match_format=MatchFormat.FOURBALL,
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert feed.matches[0].partners == ["Partner Player"]
        assert sorted(feed.matches[0].opponents) == ["Rivalone Player", "Rivaltwo Player"]


@pytest.mark.asyncio
class TestFeedOrderAndLimit:
    """El feed mezcla ambas fuentes en una única lista ordenada."""

    async def test_most_recent_first_across_both_sources(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        La partida rápida se fecha hoy y el torneo en 2026-06-01: la rápida va
        primero aunque venga de la otra fuente.
        """
        player = await create_user(user_uow, "Mixed", handicap=0)
        rival = await create_user(user_uow, "Away")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "A", "score": "2UP"},
        )
        await played_quick_match(qm_uow, course, player)

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert len(feed.matches) == 2
        assert feed.matches[0].tournament_name is None
        assert feed.matches[1].tournament_name == "Ryder Cup Test"

    async def test_limit_applies_after_merging_both_sources(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Recortar antes de mezclar dejaría fuera partidas más recientes de una
        fuente por culpa de las de la otra.
        """
        player = await create_user(user_uow, "Limited", handicap=0)
        rival = await create_user(user_uow, "Away")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "A", "score": "2UP"},
        )
        await played_quick_match(qm_uow, course, player)

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id, limit=1
        )

        assert len(feed.matches) == 1
        assert feed.matches[0].tournament_name is None


@pytest.mark.asyncio
class TestHiddenMatches:
    """Regla de #127: ocultar es por persona, no por partida."""

    async def test_a_hidden_match_leaves_the_feed_of_whoever_hid_it(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        hider = await create_user(user_uow, "Hider", handicap=0)
        other = await create_user(user_uow, "Other", handicap=0)
        course = await create_golf_course(golf_course_uow, hider.id)
        match = await played_quick_match(
            qm_uow, course, hider, others=[QuickMatchParticipant.for_user(other.id)]
        )

        async with qm_uow:
            stored = await qm_uow.quick_matches.find_by_id(match.id)
            stored.hide_for(stored.participants[0].participant_id)
            await qm_uow.quick_matches.update(stored)
            await qm_uow.commit()

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        assert (await use_case.execute(hider.id)).matches == []
        assert len((await use_case.execute(other.id)).matches) == 1


@pytest.mark.asyncio
class TestMatchesLeftOutOfStats:
    """
    El ojo (BE #242): fuera de las estadisticas, pero DENTRO del historial.

    Justo lo contrario que ocultar. Si esta lista se limitara a no enseñarlas,
    el resumen de arriba diria cero vueltas y debajo no habria nada que
    explicara por que; y si las enseñara sin marca, la contradiccion seria peor
    todavia: una vuelta a la vista que el resumen no cuenta.
    """

    async def test_the_match_stays_in_the_feed_flagged(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        player = await create_user(user_uow, "Excluder", handicap=0)
        course = await create_golf_course(golf_course_uow, player.id)
        match = await played_quick_match(qm_uow, course, player)

        async with qm_uow:
            stored = await qm_uow.quick_matches.find_by_id(match.id)
            stored.exclude_from_stats_for(stored.participants[0].participant_id)
            await qm_uow.quick_matches.update(stored)
            await qm_uow.commit()

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert len(feed.matches) == 1
        assert feed.matches[0].excluded_from_stats is True

    async def test_a_match_that_counts_is_not_flagged(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        player = await create_user(user_uow, "Counter", handicap=0)
        course = await create_golf_course(golf_course_uow, player.id)
        await played_quick_match(qm_uow, course, player)

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert feed.matches[0].excluded_from_stats is False

    async def test_the_flag_is_personal(self, user_uow, competition_uow, qm_uow, golf_course_uow):
        excluder = await create_user(user_uow, "Excluder", handicap=0)
        other = await create_user(user_uow, "Other", handicap=0)
        course = await create_golf_course(golf_course_uow, excluder.id)
        match = await played_quick_match(
            qm_uow, course, excluder, others=[QuickMatchParticipant.for_user(other.id)]
        )

        async with qm_uow:
            stored = await qm_uow.quick_matches.find_by_id(match.id)
            stored.exclude_from_stats_for(stored.participants[0].participant_id)
            await qm_uow.quick_matches.update(stored)
            await qm_uow.commit()

        use_case = _use_case(user_uow, competition_uow, qm_uow, golf_course_uow)

        assert (await use_case.execute(excluder.id)).matches[0].excluded_from_stats is True
        assert (await use_case.execute(other.id)).matches[0].excluded_from_stats is False


@pytest.mark.asyncio
class TestComparableFigures:
    """
    Golpes, hoyos y puntos Stableford en cualquier formato (FE #306).

    El historial mezclaba notaciones que no se pueden comparar entre sí —"1UP"
    de match play, "+18" de medal, "26 pts" de Stableford— y obligaba a
    traducir mentalmente antes de saber qué vuelta fue mejor. Los puntos son la
    vara común: 36 es jugar a tu hándicap, en cualquier campo y formato.
    """

    async def test_a_match_play_round_also_reports_strokes_and_points(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        player = await create_user(user_uow, "Matchplay", handicap=0)
        rival = await create_user(user_uow, "Rival", handicap=0)
        course = await create_golf_course(golf_course_uow, player.id)
        await played_quick_match(
            qm_uow,
            course,
            player,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(rival.id)],
            strokes_by_participant_index={0: 5, 1: 6},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]
        # Bogey en cada hoyo para un scratch: 90 golpes y 18 puntos
        assert entry.total_strokes == 90
        assert entry.holes_played == 18
        assert entry.stableford_points == 18
        # El resultado del match play no se pierde, solo deja de ser lo único
        assert entry.result == "WON"

    async def test_half_a_round_reports_the_holes_it_was_played_over(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Sin este dato, "45 golpes" al lado de "90 golpes" parece un juegazo en
        vez de media vuelta.
        """
        player = await create_user(user_uow, "Halfround", handicap=0)
        course = await create_golf_course(golf_course_uow, player.id)
        await played_quick_match(qm_uow, course, player, strokes_per_hole=5, holes_played=9)

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]
        assert entry.holes_played == 9
        assert entry.total_strokes == 45
        assert entry.stableford_points == 9


class TestParPorBarra:
    """
    Los puntos se cuentan contra el par de la barra que se juega.

    `reference_card` es la tarjeta derivada de la primera salida. En 25 de los
    800 campos federados el par cambia de una barra a otra —normalmente el hoyo
    que las mujeres juegan como par 5 y los hombres como par 4—, así que
    puntuar a todos contra la de referencia le cuenta a quien juega otra barra
    un birdie como par.
    """

    @staticmethod
    async def _course_with_longer_red(golf_course_uow, creator_id):
        """Rojas juegan par 5 los hoyos 1 y 2; la tarjeta del campo, par 4."""
        red_holes = [Hole(number=i, par=5 if i in (1, 2) else 4, stroke_index=i) for i in HOLES]
        tees = [
            Tee(
                color=TeeColor.YELLOW,
                gender=Gender.MALE,
                identifier="Yellow",
                course_rating=70.0,
                slope_rating=125,
                holes=[Hole(number=i, par=4, stroke_index=i) for i in HOLES],
            ),
            Tee(
                color=TeeColor.RED,
                gender=Gender.FEMALE,
                identifier="Red",
                # Rating igual a su par (74): un scratch juega a 0 y aquí solo
                # se mide el par de la barra. Con CR 72 cedería dos golpes, que
                # es correcto (BE #513) pero es otra prueba
                course_rating=74.0,
                slope_rating=130,
                holes=red_holes,
            ),
        ]
        course = GolfCourse.create(
            name="Two Cards Club",
            country_code=CountryCode("ES"),
            course_type=CourseType.STANDARD_18,
            creator_id=creator_id,
            tees=tees,
            holes=[Hole(number=i, par=4, stroke_index=i) for i in HOLES],
        )
        course.approve()
        async with golf_course_uow:
            await golf_course_uow.golf_courses.save(course)
        return course

    @pytest.mark.asyncio
    async def test_los_puntos_salen_contra_el_par_de_su_barra(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Scratch de rojas firmando 4 en todos los hoyos.

        Contra su tarjeta son dos birdies (hoyos 1 y 2, par 5) y dieciséis
        pares: 3 + 3 + 16 x 2 = 38 puntos. Contra la del campo serían 36, que es
        lo que salía antes.
        """
        user = await create_user(user_uow, "Roja", handicap=0)
        course = await self._course_with_longer_red(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow,
            course,
            user,
            scoring_format=ScoringFormat.STABLEFORD,
            strokes_per_hole=4,
            creator_tee_color=TeeColor.RED,
            creator_tee_gender=Gender.FEMALE,
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)

        assert feed.matches[0].stableford_points == 38


@pytest.mark.asyncio
class TestHandicapDeJuegoComoEnLaPartida:
    """
    Los puntos del historial salen del hándicap de juego de su barra (BE #513),
    el de la partida, con el allowance del formato: «Tu vuelta» es la real de la
    partida (Agustín, 24 oct 2026; deshace el 100 % del 18 ago).

    Campo de par 72 (par 4 en todos, stroke index 1-18). Blancas: CR 72, SR 130.
    Con 18 de índice: 21 de juego al 100 % (20 al 95 %). Todos firman bogey.
    """

    async def test_stableford_usa_la_pendiente_y_el_rating_de_su_barra(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """20 golpes al 95 %: dos en los hoyos 1-2 (3 puntos) y uno en el resto (2): 38."""
        user = await create_user(user_uow, "Blancas", handicap=18.0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow,
            course,
            user,
            scoring_format=ScoringFormat.STABLEFORD,
            strokes_per_hole=5,
            creator_tee_color=TeeColor.WHITE,
            creator_tee_gender=Gender.MALE,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)
        ).matches[0]

        assert entry.stableford_points == 38
        assert entry.score == "38 pts"

    async def test_medal_resta_el_handicap_de_juego_y_no_el_indice(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """90 brutos menos 20 de juego (95 %): 70, dos bajo par. Con el índice salía PAR."""
        user = await create_user(user_uow, "Medal", handicap=18.0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow,
            course,
            user,
            strokes_per_hole=5,
            creator_tee_color=TeeColor.WHITE,
            creator_tee_gender=Gender.MALE,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)
        ).matches[0]

        assert entry.score == "-2"

    async def test_sin_barra_juega_con_el_indice_y_el_allowance(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Sin barra que valorar, el índice hace de hándicap de juego, con el 95 %
        de la Stableford: 19 golpes, dos en el hoyo 1 (3 puntos) y uno en el
        resto: 37. Al 100 % eran 38.
        """
        user = await create_user(user_uow, "Sinbarra", handicap=20.0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow, course, user, scoring_format=ScoringFormat.STABLEFORD, strokes_per_hole=5
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)
        ).matches[0]

        assert entry.stableford_points == 37

    async def test_el_handicap_personalizado_tambien_pasa_por_la_barra(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        12 personalizado (el perfil dice 30) en blancas: 13,8 de hándicap de
        campo, 13 de juego al 95 %.

        Uno en los hoyos 1-13 (2 puntos) y ninguno en el resto (1): 31. Con el
        índice tal cual, 30; con el del perfil, muchos más.
        """
        user = await create_user(user_uow, "Personal", handicap=30.0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow,
            course,
            user,
            scoring_format=ScoringFormat.STABLEFORD,
            strokes_per_hole=5,
            creator_tee_color=TeeColor.WHITE,
            creator_tee_gender=Gender.MALE,
            creator_custom_handicap=12.0,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)
        ).matches[0]

        assert entry.stableford_points == 31

    async def test_en_match_play_la_vuelta_propia_va_con_su_handicap_contra_el_campo(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Singles al 100 % entre dos de 18: el partido se juega sin golpes, pero
        la vuelta de cada uno puntúa con su hándicap de juego de la partida, 21,
        contra el campo: no con la diferencia con el rival.

        Dos golpes en los hoyos 1-3 (3 puntos) y uno en el resto: 39.
        """
        player = await create_user(user_uow, "Singles", handicap=18.0)
        rival = await create_user(user_uow, "Rival", handicap=18.0)
        course = await create_golf_course(golf_course_uow, player.id)
        await played_quick_match(
            qm_uow,
            course,
            player,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[
                QuickMatchParticipant.for_user(
                    rival.id, tee_color=TeeColor.WHITE, tee_gender=Gender.MALE
                )
            ],
            strokes_per_hole=5,
            creator_tee_color=TeeColor.WHITE,
            creator_tee_gender=Gender.MALE,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]

        assert entry.stableford_points == 39
        assert entry.result == "HALVED"

    async def test_en_fourball_su_handicap_con_el_90_y_no_la_diferencia(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Fourball entre cuatro de 18 en blancas: el partido no da golpes (la
        diferencia es 0), pero su vuelta va con 19 de juego al 90 %: dos golpes
        en el hoyo 1 (3 puntos) y uno en el resto: 37.
        """
        player = await create_user(user_uow, "QmFourball", handicap=18.0)
        otros = [await create_user(user_uow, f"QmF{i}", handicap=18.0) for i in range(3)]
        course = await create_golf_course(golf_course_uow, player.id)
        await played_quick_match(
            qm_uow,
            course,
            player,
            scoring_format=None,
            match_format=MatchFormat.FOURBALL,
            others=[
                QuickMatchParticipant.for_user(
                    u.id, team=team, tee_color=TeeColor.WHITE, tee_gender=Gender.MALE
                )
                for u, team in zip(otros, ("A", "B", "B"), strict=True)
            ],
            strokes_per_hole=5,
            creator_tee_color=TeeColor.WHITE,
            creator_tee_gender=Gender.MALE,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]

        assert entry.stableford_points == 37

    async def test_una_partida_scratch_sigue_sin_golpes_aunque_haya_barra(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Bogey en todos sin recibir nada: 18 puntos."""
        user = await create_user(user_uow, "Scratch", handicap=18.0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow,
            course,
            user,
            scoring_format=ScoringFormat.STABLEFORD,
            strokes_per_hole=5,
            creator_tee_color=TeeColor.WHITE,
            creator_tee_gender=Gender.MALE,
            play_mode=PlayMode.SCRATCH,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)
        ).matches[0]

        assert entry.stableford_points == 18


@pytest.mark.asyncio
class TestHandicapFijadoAlEmpezar:
    """BE #514: el historial puntúa con el índice fijado al empezar, no con el del perfil de hoy."""

    async def test_un_cambio_del_perfil_no_mueve_los_puntos_de_una_partida_jugada(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Fijado 18 en blancas (20 de juego al 95 %): 38 puntos, aunque hoy el perfil diga 30."""
        user = await create_user(user_uow, "Fijado", handicap=30.0)
        course = await create_golf_course(golf_course_uow, user.id)
        await played_quick_match(
            qm_uow,
            course,
            user,
            scoring_format=ScoringFormat.STABLEFORD,
            strokes_per_hole=5,
            creator_tee_color=TeeColor.WHITE,
            creator_tee_gender=Gender.MALE,
            frozen_handicaps={user.id: 18.0},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)
        ).matches[0]

        assert entry.stableford_points == 38

    async def test_el_resultado_del_match_play_tambien_usa_lo_fijado(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Singles a la par en golpes brutos. Fijados 5 y 20, el rival recibe la
        diferencia y gana el partido, aunque hoy los dos perfiles digan 5: con
        el de hoy salía empatado.
        """
        player = await create_user(user_uow, "Bajo", handicap=5.0)
        rival = await create_user(user_uow, "Alto", handicap=5.0)
        course = await create_golf_course(golf_course_uow, player.id)
        await played_quick_match(
            qm_uow,
            course,
            player,
            scoring_format=None,
            match_format=MatchFormat.SINGLES,
            others=[QuickMatchParticipant.for_user(rival.id)],
            strokes_per_hole=5,
            frozen_handicaps={player.id: 5.0, rival.id: 20.0},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]

        assert entry.result == "LOST"


@pytest.mark.asyncio
class TestTorneoComoVueltaPropia:
    """
    Los puntos de un partido de torneo, como «Tu vuelta»: con el hándicap de
    juego del jugador en el partido, el de su tarjeta, que lleva el allowance de
    la modalidad (Agustín, 24 oct 2026), no con el reparto del partido (BE #517).
    """

    async def test_un_singles_que_no_le_da_golpes_puntua_con_su_handicap_de_juego(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Given un singles con hándicap donde el partido no le dio golpes (los
        hoyos guardan 0) y 18 de índice en blancas (21 de juego al 100 %)
        When firma 5 en los 18
        Then 39 puntos, como la misma vuelta en partida rápida. Antes, 18
        """
        player = await create_user(user_uow, "TorneoBajo")
        rival = await create_user(user_uow, "TorneoAlto")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "B", "score": "2&1"},
            own_scores_by_user_id={player.id: [5] * 18},
            play_mode=PlayMode.HANDICAP,
            tee_color=TeeColor.WHITE,
            player_handicaps={player.id: 18.0},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]

        assert entry.stableford_points == 39

    async def test_una_raya_del_torneo_cuenta_su_doble_bogey_neto(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Given el mismo singles (21 de juego: 2 golpes en el índice 1) con el
            hoyo 1 recogido
        When se lee el historial
        Then la raya cuenta como hoyo jugado y suma `par + 2 + 2` a los golpes,
            sin puntos

        «Siempre una raya es par + golpes recibidos + 2» (Agustin, 23 oct
        2026). Antes la raya de un torneo se quedaba fuera del total.
        """
        player = await create_user(user_uow, "TorneoRaya")
        rival = await create_user(user_uow, "TorneoRayaR")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "B", "score": "2&1"},
            own_scores_by_user_id={player.id: [None] + [5] * 17},
            play_mode=PlayMode.HANDICAP,
            tee_color=TeeColor.WHITE,
            player_handicaps={player.id: 18.0},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]

        assert entry.total_strokes == 17 * 5 + 8
        assert entry.holes_played == 18
        # 39 de la vuelta de cincos, menos los 3 que valía el 5 del hoyo 1
        assert entry.stableford_points == 36

    async def test_en_fourball_su_handicap_con_el_90_y_no_la_diferencia(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Given un fourball con 18 de índice en blancas (20,7 de campo) en el que
            el partido le guardó 0 golpes (es el más bajo: la diferencia)
        When firma 5 en los 18
        Then 37: 19 de juego al 90 %, dos golpes en el hoyo 1 (3 puntos) y uno
            en el resto (2). Con la diferencia salían 18
        """
        player = await create_user(user_uow, "Fourball")
        partner = await create_user(user_uow, "FourballP")
        rival = await create_user(user_uow, "FourballR")
        rival2 = await create_user(user_uow, "FourballR2")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id, partner.id],
            team_b_user_ids=[rival.id, rival2.id],
            round_date=date(2026, 6, 1),
            result={"winner": "B", "score": "2&1"},
            match_format=MatchFormat.FOURBALL,
            own_scores_by_user_id={player.id: [5] * 18},
            play_mode=PlayMode.HANDICAP,
            tee_color=TeeColor.WHITE,
            player_handicaps={player.id: 18.0},
            match_handicaps={player.id: 0},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]

        assert entry.stableford_points == 37

    async def test_sin_indice_guardado_usa_el_del_perfil(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Given un singles sin índice guardado y 18 en el perfil When firma 5 Then 39, como con el guardado."""
        player = await create_user(user_uow, "TorneoPerfil", handicap=18.0)
        rival = await create_user(user_uow, "TorneoPerfilR")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "B", "score": "2&1"},
            own_scores_by_user_id={player.id: [5] * 18},
            play_mode=PlayMode.HANDICAP,
            tee_color=TeeColor.WHITE,
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]

        assert entry.stableford_points == 39

    async def test_una_competicion_scratch_puntua_sin_golpes(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Given una competición scratch con 18 de índice When firma 5 Then 18 puntos, sin golpes."""
        player = await create_user(user_uow, "TorneoScratch", handicap=18.0)
        rival = await create_user(user_uow, "TorneoScratchR")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "B", "score": "2&1"},
            own_scores_by_user_id={player.id: [5] * 18},
            play_mode=PlayMode.SCRATCH,
            tee_color=TeeColor.WHITE,
            player_handicaps={player.id: 18.0},
        )

        entry = (
            await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(player.id)
        ).matches[0]

        assert entry.stableford_points == 18


@pytest.mark.asyncio
class TestMatchName:
    """
    El nombre que le puso quien creó la partida rápida (BE #261). Sin él, el
    historial no tenía con qué titular la fila y el cliente acababa poniendo el
    nombre del rival donde se espera el de la partida.
    """

    async def test_a_quick_match_carries_the_name_it_was_created_with(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        player = await create_user(user_uow, "Named", handicap=0)
        course = await create_golf_course(golf_course_uow, player.id)
        await played_quick_match(qm_uow, course, player, name="Meis Fourball")

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert feed.matches[0].match_name == "Meis Fourball"

    async def test_a_quick_match_is_dated_the_day_it_started(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """Creada el viernes para el domingo: en el historial, del domingo (24 oct 2026)."""
        player = await create_user(user_uow, "Dated", handicap=0)
        course = await create_golf_course(golf_course_uow, player.id)
        match = await played_quick_match(qm_uow, course, player)
        match._created_at = datetime(2026, 10, 16, 18, 0)
        match._started_at = datetime(2026, 10, 18, 8, 0)

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert feed.matches[0].date == date(2026, 10, 18)

    async def test_h5_a_quick_match_sends_when_it_was_played_in_utc(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        H5 (25 oct 2026): `date` es el día en UTC, y una partida empezada a las
        22:30 UTC es del día siguiente en Madrid. `played_at`, con su zona, deja
        que el cliente la ponga en su hora local, como Actividad.
        """
        player = await create_user(user_uow, "Late", handicap=0)
        course = await create_golf_course(golf_course_uow, player.id)
        match = await played_quick_match(qm_uow, course, player)
        match._created_at = datetime(2026, 10, 15, 18, 0)
        match._started_at = datetime(2026, 10, 21, 22, 30)

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert feed.matches[0].played_at == datetime(2026, 10, 21, 22, 30, tzinfo=UTC)
        assert feed.matches[0].played_at.tzinfo is not None
        assert feed.matches[0].date == date(2026, 10, 21)

    async def test_a_quick_match_without_a_name_sends_null(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        El nombre es opcional, y quien no lo puso no tiene que recibir una
        cadena vacía que el cliente confunda con un nombre de verdad.
        """
        player = await create_user(user_uow, "Nameless", handicap=0)
        course = await create_golf_course(golf_course_uow, player.id)
        await played_quick_match(qm_uow, course, player)

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert feed.matches[0].match_name is None

    async def test_a_tournament_match_has_no_name_of_its_own(
        self, user_uow, competition_uow, qm_uow, golf_course_uow
    ):
        """
        Tiene el de su competición, y ese ya viaja en `tournament_name`.
        """
        player = await create_user(user_uow, "Tourney", handicap=0)
        rival = await create_user(user_uow, "Away")
        course = await create_golf_course(golf_course_uow, player.id)
        await played_competition_match(
            competition_uow,
            course,
            team_a_user_ids=[player.id],
            team_b_user_ids=[rival.id],
            round_date=date(2026, 6, 1),
            result={"winner": "A", "score": "2UP"},
        )

        feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(
            player.id
        )

        assert feed.matches[0].match_name is None
        assert feed.matches[0].tournament_name == "Ryder Cup Test"


async def test_a_first_name_only_slot_shows_just_its_name(
    user_uow, competition_uow, qm_uow, golf_course_uow
):
    """
    Given: una partida contra el hueco reservado «Juan», sin apellido (ADR-066)
    When: se piden las partidas recientes
    Then: el rival es «Juan», sin nada detrás
    """
    user = await create_user(user_uow, "Host", handicap=0)
    course = await create_golf_course(golf_course_uow, user.id)
    await played_quick_match(
        qm_uow,
        course,
        user,
        others=[QuickMatchParticipant.for_guest("Juan", None, handicap=0, reserved_for_link=True)],
    )

    feed = await _use_case(user_uow, competition_uow, qm_uow, golf_course_uow).execute(user.id)

    assert feed.matches[0].opponents == ["Juan"]
