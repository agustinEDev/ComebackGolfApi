"""Tests para ReassignMatchPlayersUseCase."""

import copy
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.round_match_dto import (
    ReassignMatchPlayersRequestDTO,
)
from src.modules.competition.application.exceptions import (
    NotCompetitionCreatorError,
    PlayerNoLongerAvailableError,
)
from src.modules.competition.application.use_cases.reassign_match_players_use_case import (
    MatchNotScheduledError,
    PlayerNotInTeamError,
    ReassignMatchPlayersUseCase,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.entities.team_assignment import (
    TeamAssignment as TeamAssignmentEntity,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_name import (
    CompetitionName,
)
from src.modules.competition.domain.value_objects.date_range import DateRange
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.location import Location
from src.modules.competition.domain.value_objects.match_id import MatchId
from src.modules.competition.domain.value_objects.match_player import MatchPlayer
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.competition.domain.value_objects.team_assignment import TeamAssignment
from src.modules.competition.domain.value_objects.team_assignment_mode import (
    TeamAssignmentMode,
)
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.golf_course.domain.entities.golf_course import GolfCourse
from src.modules.golf_course.domain.entities.hole import Hole
from src.modules.golf_course.domain.entities.tee import Tee
from src.modules.golf_course.domain.repositories.golf_course_repository import (
    IGolfCourseRepository,
)
from src.modules.golf_course.domain.value_objects.course_type import CourseType
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.gender import Gender
from src.shared.domain.value_objects.match_format import MatchFormat
from src.shared.domain.value_objects.play_mode import PlayMode

pytestmark = pytest.mark.asyncio


class _BuzonQueApunta:
    """Apunta lo que se encola (ADR-063)."""

    def __init__(self):
        self.avisos = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)

    async def traslada_origenes(self, de_a):
        return None


class TestReassignMatchPlayersUseCase:
    """Suite de tests para el caso de uso ReassignMatchPlayersUseCase."""

    @pytest.fixture
    def uow(self) -> InMemoryUnitOfWork:
        """Fixture que proporciona una Unit of Work en memoria para cada test."""
        return InMemoryUnitOfWork()

    @pytest.fixture
    def creator_id(self) -> UserId:
        """Fixture que proporciona un ID de usuario creador."""
        return UserId(uuid4())

    @pytest.fixture
    def golf_course_id(self) -> GolfCourseId:
        """Fixture que proporciona un ID de campo de golf."""
        return GolfCourseId(uuid4())

    @pytest.fixture
    def gc_repo(self) -> AsyncMock:
        """Fixture que proporciona un mock del repositorio de campos de golf."""
        repo = AsyncMock(spec=IGolfCourseRepository)
        repo.find_by_id = AsyncMock(return_value=None)
        return repo

    @pytest.fixture
    def user_repo(self) -> AsyncMock:
        """Fixture que proporciona un mock del repositorio de usuarios."""
        repo = AsyncMock(spec=UserRepositoryInterface)
        repo.find_by_id = AsyncMock(return_value=None)
        # Bloquear para emparejar (ADR-059): aquí todas las cuentas existen
        repo.lock_for_pairing = AsyncMock(side_effect=set)
        return repo

    async def _create_closed_competition(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
    ) -> Competition:
        """
        Helper que crea una competicion en estado CLOSED.

        Returns:
            Competition en estado CLOSED.
        """
        competition = Competition.create(
            id=CompetitionId(uuid4()),
            creator_id=creator_id,
            name=CompetitionName("Test Competition"),
            dates=DateRange(start_date=date(2026, 6, 1), end_date=date(2026, 6, 3)),
            location=Location(main_country=CountryCode("ES")),
            play_mode=PlayMode.SCRATCH,
            max_players=24,
            team_assignment=TeamAssignment.MANUAL,
            team_1_name="Team A",
            team_2_name="Team B",
        )
        competition.activate()
        competition.close_enrollments()

        async with uow:
            await uow.competitions.add(competition)

        return competition

    async def _setup_teams_and_enrollments(
        self,
        uow: InMemoryUnitOfWork,
        competition: Competition,
    ):
        """
        Helper que crea 4 jugadores (2 por equipo), enrollments APPROVED y team assignment.

        Returns:
            Tuple: (player1, player2, player3, player4) where 1,2 = Team A; 3,4 = Team B.
        """
        player1 = UserId(uuid4())
        player2 = UserId(uuid4())
        player3 = UserId(uuid4())
        player4 = UserId(uuid4())

        # Crear enrollments APPROVED para los 4 jugadores
        for player_id in [player1, player2, player3, player4]:
            enrollment = Enrollment.direct_enroll(
                id=EnrollmentId.generate(),
                competition_id=competition.id,
                user_id=player_id,
                tee_color=TeeColor.YELLOW,
            )
            async with uow:
                await uow.enrollments.add(enrollment)

        # Crear team assignment
        team_assignment = TeamAssignmentEntity.create(
            competition_id=competition.id,
            mode=TeamAssignmentMode.MANUAL,
            team_a_player_ids=[player1, player2],
            team_b_player_ids=[player3, player4],
        )
        async with uow:
            await uow.team_assignments.add(team_assignment)

        return player1, player2, player3, player4

    async def test_should_reassign_players_successfully(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que se pueden reasignar jugadores de un partido exitosamente.

        Given: Una competicion CLOSED con equipos asignados y un partido SCHEDULED
        When: El creador reasigna nuevos jugadores del mismo equipo
        Then: Se crea un nuevo partido con los nuevos jugadores en estado SCHEDULED
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        player1, player2, player3, player4 = await self._setup_teams_and_enrollments(
            uow, competition
        )

        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        round_entity.mark_teams_assigned()
        round_entity.mark_matches_generated()

        # Match original: player1 vs player3
        original_player_a = MatchPlayer.create(
            user_id=player1,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
            tee_gender=Gender.MALE,
        )
        original_player_b = MatchPlayer.create(
            user_id=player3,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
            tee_gender=Gender.MALE,
        )
        match = Match.create(
            round_id=round_entity.id,
            match_number=1,
            team_a_players=[original_player_a],
            team_b_players=[original_player_b],
        )

        async with uow:
            await uow.rounds.add(round_entity)
            await uow.matches.add(match)

        buzon = _BuzonQueApunta()
        use_case = ReassignMatchPlayersUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
            buzon=buzon,
        )

        # Reasignar: player2 (Team A) vs player4 (Team B)
        request = ReassignMatchPlayersRequestDTO(
            match_id=match.id.value,
            team_a_player_ids=[player2.value],
            team_b_player_ids=[player4.value],
        )

        # Act
        response = await use_case.execute(request, creator_id)

        # Assert
        assert response.new_status == "SCHEDULED"
        # El nuevo match tiene un ID diferente al original
        assert response.match_id != match.id.value

        # BE #520: el partido nuevo nace con sus marcadores sorteados, como al
        # generar. Sin ellos la app no podía anotarlo (no manda nada sin
        # asignación) y la regla del marcador asignado no tenía a quién mirar
        async with uow:
            nuevo = await uow.matches.find_by_id(MatchId(response.match_id))
        assert {(a.scorer_user_id, a.marks_user_id) for a in nuevo.marker_assignments} == {
            (player2, player4),
            (player4, player2),
        }
        # ADR-063: los que salen (1 y 3) y los que entran (2 y 4), y nadie más
        assert {x.user_id for x in buzon.avisos} == {player1, player2, player3, player4}

    async def _partido_listo_para_reasignar(self, uow, creator_id, golf_course_id):
        """Un partido SCHEDULED (1 contra 3) y la petición de cambiarlo por 2 contra 4."""
        competition = await self._create_closed_competition(uow, creator_id)
        player1, player2, player3, player4 = await self._setup_teams_and_enrollments(
            uow, competition
        )
        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        round_entity.mark_teams_assigned()
        round_entity.mark_matches_generated()

        def jugador(uid):
            return MatchPlayer.create(
                user_id=uid,
                playing_handicap=0,
                tee_color=TeeColor.YELLOW,
                strokes_received=[],
                tee_gender=Gender.MALE,
            )

        match = Match.create(
            round_id=round_entity.id,
            match_number=1,
            team_a_players=[jugador(player1)],
            team_b_players=[jugador(player3)],
        )
        async with uow:
            await uow.rounds.add(round_entity)
            await uow.matches.add(match)
        peticion = ReassignMatchPlayersRequestDTO(
            match_id=match.id.value,
            team_a_player_ids=[player2.value],
            team_b_player_ids=[player4.value],
        )
        return match, peticion, (player2, player4)

    async def test_reasignar_bloquea_a_los_jugadores_nuevos_antes_de_guardar(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        """
        Given: Un partido que se reasigna a dos jugadores nuevos
        When: Se reasigna
        Then: Se bloquean (FOR KEY SHARE) los dos antes de guardar el partido nuevo: un
              borrado de cuenta a la vez espera, o la reasignación lo ve (ADR-059)
        """
        _, peticion, nuevos = await self._partido_listo_para_reasignar(
            uow, creator_id, golf_course_id
        )
        orden: list[object] = []
        guarda = uow.matches.add

        async def bloquea(user_ids):
            orden.append(set(user_ids))
            return set(user_ids)

        async def anade(match):
            orden.append("partido")
            await guarda(match)

        user_repo.lock_for_pairing = bloquea
        uow.matches.add = anade

        await ReassignMatchPlayersUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        ).execute(peticion, creator_id)

        assert orden == [set(nuevos), "partido"]

    async def test_reasignar_a_un_jugador_que_ya_no_esta_da_conflicto(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        """
        Given: Uno de los jugadores nuevos se dio de baja mientras se reasignaba
        When: Se reasigna
        Then: PlayerNoLongerAvailableError (409) y no se guarda ningún partido nuevo
        """
        _, peticion, nuevos = await self._partido_listo_para_reasignar(
            uow, creator_id, golf_course_id
        )
        anade = AsyncMock()

        async def falta_uno(user_ids):
            return {nuevos[0]}

        user_repo.lock_for_pairing = falta_uno
        uow.matches.add = anade

        with pytest.raises(PlayerNoLongerAvailableError):
            await ReassignMatchPlayersUseCase(
                uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
            ).execute(peticion, creator_id)

        anade.assert_not_awaited()

    async def test_should_fail_when_match_not_scheduled(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que no se pueden reasignar jugadores si el partido no esta SCHEDULED.

        Given: Una competicion CLOSED con un partido en estado IN_PROGRESS
        When: El creador intenta reasignar jugadores
        Then: Se lanza MatchNotScheduledError
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        player1, _player2, player3, player4 = await self._setup_teams_and_enrollments(
            uow, competition
        )

        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        round_entity.mark_teams_assigned()
        round_entity.mark_matches_generated()

        player_a = MatchPlayer.create(
            user_id=player1,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
            tee_gender=Gender.MALE,
        )
        player_b = MatchPlayer.create(
            user_id=player3,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
            tee_gender=Gender.MALE,
        )
        match = Match.create(
            round_id=round_entity.id,
            match_number=1,
            team_a_players=[player_a],
            team_b_players=[player_b],
        )
        match.start()  # IN_PROGRESS

        async with uow:
            await uow.rounds.add(round_entity)
            await uow.matches.add(match)

        use_case = ReassignMatchPlayersUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
        )
        request = ReassignMatchPlayersRequestDTO(
            match_id=match.id.value,
            team_a_player_ids=[_player2.value],
            team_b_player_ids=[player4.value],
        )

        # Act & Assert
        with pytest.raises(MatchNotScheduledError):
            await use_case.execute(request, creator_id)

    async def test_should_fail_when_player_not_in_team(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que no se puede asignar un jugador del equipo B en el slot del equipo A.

        Given: Una competicion CLOSED con equipos definidos y un partido SCHEDULED
        When: El creador intenta poner un jugador de Team B en la posicion de Team A
        Then: Se lanza PlayerNotInTeamError
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        player1, _player2, player3, player4 = await self._setup_teams_and_enrollments(
            uow, competition
        )

        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        round_entity.mark_teams_assigned()
        round_entity.mark_matches_generated()

        player_a = MatchPlayer.create(
            user_id=player1,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
            tee_gender=Gender.MALE,
        )
        player_b = MatchPlayer.create(
            user_id=player3,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
            tee_gender=Gender.MALE,
        )
        match = Match.create(
            round_id=round_entity.id,
            match_number=1,
            team_a_players=[player_a],
            team_b_players=[player_b],
        )

        async with uow:
            await uow.rounds.add(round_entity)
            await uow.matches.add(match)

        use_case = ReassignMatchPlayersUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
        )

        # player3 pertenece al Team B, no al Team A
        request = ReassignMatchPlayersRequestDTO(
            match_id=match.id.value,
            team_a_player_ids=[player3.value],
            team_b_player_ids=[player4.value],
        )

        # Act & Assert
        with pytest.raises(PlayerNotInTeamError):
            await use_case.execute(request, creator_id)

    async def test_should_recalculate_handicaps(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que en modo SCRATCH los handicaps se recalculan a 0.

        Given: Una competicion SCRATCH CLOSED con un partido SCHEDULED
        When: El creador reasigna jugadores
        Then: El nuevo partido tiene playing_handicap=0 para ambos jugadores
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        player1, player2, player3, player4 = await self._setup_teams_and_enrollments(
            uow, competition
        )

        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        round_entity.mark_teams_assigned()
        round_entity.mark_matches_generated()

        original_player_a = MatchPlayer.create(
            user_id=player1,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
            tee_gender=Gender.MALE,
        )
        original_player_b = MatchPlayer.create(
            user_id=player3,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
            tee_gender=Gender.MALE,
        )
        match = Match.create(
            round_id=round_entity.id,
            match_number=1,
            team_a_players=[original_player_a],
            team_b_players=[original_player_b],
        )

        async with uow:
            await uow.rounds.add(round_entity)
            await uow.matches.add(match)

        use_case = ReassignMatchPlayersUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
        )

        request = ReassignMatchPlayersRequestDTO(
            match_id=match.id.value,
            team_a_player_ids=[player2.value],
            team_b_player_ids=[player4.value],
        )

        # Act
        response = await use_case.execute(request, creator_id)

        # Assert - SCRATCH mode: handicap strokes should be 0
        assert response.handicap_strokes_given == 0
        assert response.strokes_given_to_team == ""
        assert response.new_status == "SCHEDULED"

    async def test_should_apply_competition_max_playing_handicap_cap(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que la reasignacion respeta el cap max_playing_handicap de la competicion.

        Given: Una competicion HANDICAP con max_playing_handicap=10 y un jugador
               con custom_handicap=30 (muy por encima del cap)
        When: El creador reasigna ese jugador a un partido
        Then: El playing_handicap resultante queda acotado a 10, no a 30
        """
        # Arrange - Competicion en modo HANDICAP con cap de 10
        competition = Competition.create(
            id=CompetitionId(uuid4()),
            creator_id=creator_id,
            name=CompetitionName("Capped Handicap Cup"),
            dates=DateRange(start_date=date(2026, 6, 1), end_date=date(2026, 6, 3)),
            location=Location(main_country=CountryCode("ES")),
            play_mode=PlayMode.HANDICAP,
            max_players=24,
            team_assignment=TeamAssignment.MANUAL,
            team_1_name="Team A",
            team_2_name="Team B",
            max_playing_handicap=10,
        )
        competition.activate()
        competition.close_enrollments()

        async with uow:
            await uow.competitions.add(competition)

        player1 = UserId(uuid4())
        player2 = UserId(uuid4())
        player3 = UserId(uuid4())
        player4 = UserId(uuid4())

        # Enrollments con custom_handicap muy por encima del cap de la competicion
        for player_id in [player1, player2, player3, player4]:
            enrollment = Enrollment.direct_enroll(
                id=EnrollmentId.generate(),
                competition_id=competition.id,
                user_id=player_id,
                custom_handicap=Decimal("30"),
                tee_color=TeeColor.YELLOW,
            )
            async with uow:
                await uow.enrollments.add(enrollment)

        team_assignment = TeamAssignmentEntity.create(
            competition_id=competition.id,
            mode=TeamAssignmentMode.MANUAL,
            team_a_player_ids=[player1, player2],
            team_b_player_ids=[player3, player4],
        )
        async with uow:
            await uow.team_assignments.add(team_assignment)

        # Campo de golf con tee neutro (slope 113, course_rating == par total)
        # para que el Course Handicap resultante sea igual al handicap_index (30)
        holes = [Hole(number=i, par=4, stroke_index=i) for i in range(1, 19)]
        tees = [
            Tee(
                color=TeeColor.YELLOW,
                gender=None,
                identifier="White",
                course_rating=72.0,
                slope_rating=113,
            ),
            Tee(
                color=TeeColor.WHITE,
                gender=None,
                identifier="Black",
                course_rating=74.0,
                slope_rating=125,
            ),
        ]
        golf_course = GolfCourse.create(
            name="Test Course",
            country_code=CountryCode("ES"),
            course_type=CourseType.STANDARD_18,
            creator_id=creator_id,
            tees=tees,
            holes=holes,
        )
        gc_repo.find_by_id = AsyncMock(return_value=golf_course)

        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        round_entity.mark_teams_assigned()
        round_entity.mark_matches_generated()

        original_player_a = MatchPlayer.create(
            user_id=player1,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
        )
        original_player_b = MatchPlayer.create(
            user_id=player3,
            playing_handicap=0,
            tee_color=TeeColor.YELLOW,
            strokes_received=[],
        )
        match = Match.create(
            round_id=round_entity.id,
            match_number=1,
            team_a_players=[original_player_a],
            team_b_players=[original_player_b],
        )

        async with uow:
            await uow.rounds.add(round_entity)
            await uow.matches.add(match)

        use_case = ReassignMatchPlayersUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
        )

        request = ReassignMatchPlayersRequestDTO(
            match_id=match.id.value,
            team_a_player_ids=[player2.value],
            team_b_player_ids=[player4.value],
        )

        # Act
        response = await use_case.execute(request, creator_id)

        # Assert - El playing handicap resultante debe quedar acotado a 10
        async with uow:
            new_match = await uow.matches.find_by_id(MatchId(response.match_id))
        assert new_match.team_a_players[0].playing_handicap == 10
        assert new_match.team_b_players[0].playing_handicap == 10

    async def _partido_programado(self, uow, creator_id, golf_course_id):
        """Una competición cerrada con equipos y un individual programado (1 contra 3)."""
        competition = await self._create_closed_competition(uow, creator_id)
        player1, player2, player3, player4 = await self._setup_teams_and_enrollments(
            uow, competition
        )
        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        round_entity.mark_teams_assigned()
        round_entity.mark_matches_generated()
        jugadores = [
            MatchPlayer.create(
                user_id=uid,
                playing_handicap=0,
                tee_color=TeeColor.YELLOW,
                strokes_received=[],
                tee_gender=Gender.MALE,
            )
            for uid in (player1, player3)
        ]
        match = Match.create(
            round_id=round_entity.id,
            match_number=1,
            team_a_players=[jugadores[0]],
            team_b_players=[jugadores[1]],
        )
        async with uow:
            await uow.rounds.add(round_entity)
            await uow.matches.add(match)
        peticion = ReassignMatchPlayersRequestDTO(
            match_id=match.id.value,
            team_a_player_ids=[player2.value],
            team_b_player_ids=[player4.value],
        )
        return competition, match, peticion

    @staticmethod
    def _apuntar(uow, orden):
        """Apunta en `orden` cuándo se bloquea la competición y cuándo se lee el partido."""
        for repo, nombre in (
            (uow.competitions, "find_by_id_for_update"),
            (uow.matches, "find_by_id"),
            (uow.matches, "find_by_id_for_update"),
        ):
            original = getattr(repo, nombre)

            async def espia(*args, _original=original, _nombre=nombre, _repo=repo, **kwargs):
                orden.append(f"{type(_repo).__name__}.{_nombre}")
                return await _original(*args, **kwargs)

            setattr(repo, nombre, AsyncMock(side_effect=espia))

    async def test_reassign_reads_the_match_state_only_after_locking_the_competition(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Given un partido programado
        When el organizador lo reasigna
        Then el partido cuyo estado se comprueba se lee con bloqueo DESPUÉS de bloquear
            la competición: sin eso, otro podía empezarlo entre la lectura y el cambio
        """
        _, _, peticion = await self._partido_programado(uow, creator_id, golf_course_id)
        orden: list[str] = []
        self._apuntar(uow, orden)

        await ReassignMatchPlayersUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        ).execute(peticion, creator_id)

        bloqueo = orden.index("InMemoryCompetitionRepository.find_by_id_for_update")
        assert "InMemoryMatchRepository.find_by_id_for_update" in orden[bloqueo:]

    async def test_reassign_a_match_that_started_while_locking_is_rejected(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Given un partido programado al leerlo, que otro empieza antes del bloqueo
        When el organizador lo reasigna
        Then se rechaza con MatchNotScheduledError (el 400 que da hoy la ruta):
            cuenta el estado leído con el bloqueo, no el de antes
        """
        _, match, peticion = await self._partido_programado(uow, creator_id, golf_course_id)
        empezado = copy.deepcopy(match)
        empezado.start()
        uow.matches.find_by_id_for_update = AsyncMock(return_value=empezado)

        with pytest.raises(MatchNotScheduledError):
            await ReassignMatchPlayersUseCase(
                uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
            ).execute(peticion, creator_id)

    async def test_reassign_by_someone_else_is_forbidden_without_locking(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Given un partido programado
        When alguien que no organiza intenta reasignarlo
        Then 403 sin llegar a bloquear la competición ni el partido
        """
        _, _, peticion = await self._partido_programado(uow, creator_id, golf_course_id)
        orden: list[str] = []
        self._apuntar(uow, orden)

        with pytest.raises(NotCompetitionCreatorError):
            await ReassignMatchPlayersUseCase(
                uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
            ).execute(peticion, UserId(uuid4()))

        assert not any(llamada.endswith("for_update") for llamada in orden)

    async def test_reassign_locks_the_competition_like_the_other_paths(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Given un partido programado de una competición con equipos
        When el organizador reasigna sus jugadores
        Then la competición se lee con bloqueo, como al generar, al abrir los sobres,
            en las partidas y al cambiar las barras (BE #912): que nadie cambie unas
            barras o genere otra sesión entre la lectura y la escritura
        """
        competition = await self._create_closed_competition(uow, creator_id)
        player1, player2, player3, player4 = await self._setup_teams_and_enrollments(
            uow, competition
        )
        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        round_entity.mark_teams_assigned()
        round_entity.mark_matches_generated()
        jugadores = [
            MatchPlayer.create(
                user_id=uid,
                playing_handicap=0,
                tee_color=TeeColor.YELLOW,
                strokes_received=[],
                tee_gender=Gender.MALE,
            )
            for uid in (player1, player3)
        ]
        match = Match.create(
            round_id=round_entity.id,
            match_number=1,
            team_a_players=[jugadores[0]],
            team_b_players=[jugadores[1]],
        )
        async with uow:
            await uow.rounds.add(round_entity)
            await uow.matches.add(match)
        uow.competitions.find_by_id_for_update = AsyncMock(
            wraps=uow.competitions.find_by_id_for_update
        )

        await ReassignMatchPlayersUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        ).execute(
            ReassignMatchPlayersRequestDTO(
                match_id=match.id.value,
                team_a_player_ids=[player2.value],
                team_b_player_ids=[player4.value],
            ),
            creator_id,
        )

        uow.competitions.find_by_id_for_update.assert_awaited_once_with(competition.id)
