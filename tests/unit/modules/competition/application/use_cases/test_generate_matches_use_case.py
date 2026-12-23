"""Tests para GenerateMatchesUseCase."""

from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.round_match_dto import (
    GenerateMatchesRequestDTO,
    ManualPairingDTO,
)
from src.modules.competition.application.exceptions import (
    PairingPlayerNotInTeamError,
    PlayerNoLongerAvailableError,
)
from src.modules.competition.application.services.bloqueos_al_generar import (
    NoTeamAssignmentError,
    PairedPlayersNotEnrolledError,
)
from src.modules.competition.application.services.match_players_builder import TeeColorNotFoundError
from src.modules.competition.application.use_cases.generate_matches_use_case import (
    GenerateMatchesUseCase,
    InsufficientPlayersError,
    NotCompetitionCreatorError,
    RoundNotFoundError,
    RoundNotPendingMatchesError,
    motivo_apuntado,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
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
from src.modules.competition.domain.value_objects.enrollment_status import (
    EnrollmentStatus,
)
from src.modules.competition.domain.value_objects.location import Location
from src.modules.competition.domain.value_objects.match_generation_block import (
    MISSING_ENROLLMENT,
    MISSING_TEE_COLOR,
    NO_GOLF_COURSE,
    NO_TEAMS,
    NOT_ENOUGH_PLAYERS,
    PLAYERS_WITHOUT_TEE,
    MatchGenerationBlock,
)
from src.modules.competition.domain.value_objects.round_status import RoundStatus
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.competition.domain.value_objects.team_assignment import TeamAssignment
from src.modules.competition.domain.value_objects.team_assignment_mode import (
    TeamAssignmentMode,
)
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.user.domain.value_objects.handicap import Handicap
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_en_utc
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


class TestGenerateMatchesUseCase:
    """Suite de tests para el caso de uso GenerateMatchesUseCase."""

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
        repo = AsyncMock()
        repo.find_by_id = AsyncMock(return_value=None)
        return repo

    @pytest.fixture
    def user_repo(self) -> AsyncMock:
        """Fixture que proporciona un mock del repositorio de usuarios."""
        repo = AsyncMock()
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

    async def _create_round_pending_matches(
        self,
        uow: InMemoryUnitOfWork,
        competition: Competition,
        golf_course_id: GolfCourseId,
        match_format: MatchFormat = MatchFormat.SINGLES,
    ) -> Round:
        """
        Helper que crea una ronda en estado PENDING_MATCHES.

        Returns:
            Round en estado PENDING_MATCHES.
        """
        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=match_format,
        )
        round_entity.mark_teams_assigned()

        async with uow:
            await uow.rounds.add(round_entity)

        return round_entity

    async def _create_teams_and_enrollments(
        self,
        uow: InMemoryUnitOfWork,
        competition: Competition,
        team_a_size: int = 2,
        team_b_size: int = 2,
    ) -> tuple[list[UserId], list[UserId]]:
        """
        Helper que crea asignacion de equipos y enrollments aprobados.

        Returns:
            Tupla con (team_a_player_ids, team_b_player_ids).
        """
        team_a = [UserId(uuid4()) for _ in range(team_a_size)]
        team_b = [UserId(uuid4()) for _ in range(team_b_size)]

        # Crear team assignment entity
        team_assignment = TeamAssignmentEntity.create(
            competition_id=competition.id,
            mode=TeamAssignmentMode.MANUAL,
            team_a_player_ids=team_a,
            team_b_player_ids=team_b,
        )
        async with uow:
            await uow.team_assignments.add(team_assignment)

        # Crear enrollments aprobados para todos los jugadores
        for uid in team_a + team_b:
            enrollment = Enrollment(
                id=EnrollmentId.generate(),
                competition_id=competition.id,
                user_id=uid,
                status=EnrollmentStatus.APPROVED,
            )
            async with uow:
                await uow.enrollments.add(enrollment)

        return team_a, team_b

    async def test_should_generate_singles_matches_auto(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que se generan partidos SINGLES automaticamente.

        Given: Competicion CLOSED con ronda PENDING_MATCHES y equipos 2v2
        When: Se generan partidos AUTO en modo SCRATCH SINGLES
        Then: Se crean 2 partidos y la ronda pasa a SCHEDULED
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments(uow, competition, 2, 2)

        buzon = _BuzonQueApunta()
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo, buzon=buzon
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act
        response = await use_case.execute(request, creator_id)

        # Assert
        assert response.matches_generated == 2
        assert response.round_status == "SCHEDULED"
        assert response.round_id == round_entity.id.value
        # ADR-063: el organizador y los cuatro jugadores de los partidos nuevos
        assert creator_id in {x.user_id for x in buzon.avisos}
        assert len(buzon.avisos) == 5

    @pytest.mark.parametrize("a_mano", [False, True])
    async def test_generar_bloquea_a_los_jugadores_antes_de_guardar_cada_partido(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
        a_mano: bool,
    ):
        """
        Given: Una ronda lista para emparejar 2 contra 2 en individual, por ranking o a mano
        When: Se generan los partidos
        Then: Antes de guardar cada partido se bloquean (FOR KEY SHARE, en el repositorio de
              usuarios, en la misma transacción) sus jugadores: un
              borrado de cuenta a la vez espera, o el emparejamiento lo ve (ADR-059)
        """
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        team_a, team_b = await self._create_teams_and_enrollments(uow, competition, 2, 2)
        a_mano_pairings = [
            ManualPairingDTO(team_a_player_ids=[a.value], team_b_player_ids=[b.value])
            for a, b in zip(team_a, team_b, strict=True)
        ]
        orden: list[str] = []
        guarda = uow.matches.add

        async def bloquea(user_ids):
            orden.append(f"bloqueo:{len(user_ids)}")
            return set(user_ids)

        async def anade(match):
            orden.append("partido")
            await guarda(match)

        user_repo.lock_for_pairing = bloquea
        uow.matches.add = anade

        await GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        ).execute(
            GenerateMatchesRequestDTO(
                round_id=round_entity.id.value,
                manual_pairings=a_mano_pairings if a_mano else None,
            ),
            creator_id,
        )

        assert orden == ["bloqueo:2", "partido", "bloqueo:2", "partido"]

    async def test_generar_con_un_jugador_que_ya_no_esta_da_conflicto_sin_guardar(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Given: Un jugador del emparejamiento que se dio de baja mientras se generaba
        When: Se generan los partidos
        Then: PlayerNoLongerAvailableError (409, el organizador lo reintenta) y ningún
              partido guardado
        """
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments(uow, competition, 2, 2)

        async def falta_uno(user_ids):
            return set(list(user_ids)[1:])

        user_repo.lock_for_pairing = falta_uno

        with pytest.raises(PlayerNoLongerAvailableError) as error:
            await GenerateMatchesUseCase(
                uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
            ).execute(GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id)

        assert await uow.matches.find_by_round(round_entity.id) == []
        # Qué cuenta falta va aparte (al log); el mensaje del 409 es fijo
        assert len(error.value.missing_user_ids) == 1
        assert str(error.value.missing_user_ids[0]) not in str(error.value)

    @pytest.mark.parametrize(
        ("match_format", "partidos"),
        [
            (MatchFormat.SINGLES, 60),  # 1 contra 1
            (MatchFormat.FOURBALL, 30),  # 2 contra 2
            (MatchFormat.FOURSOMES, 30),  # 2 contra 2
        ],
    )
    async def test_generates_a_match_for_every_player_past_one_hundred(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
        match_format: MatchFormat,
        partidos: int,
    ):
        """
        Given equipos de 60 contra 60, 120 aprobados, emparejados a mano (BE #314)
        When se generan los partidos de cada formato
        Then juegan los 120: 60 individuales, o 30 de fourball o foursomes. Con
        el límite oculto de 100, el mapa de inscripciones se quedaba sin los
        jugadores a partir del 101 y la generación los rechazaba como no inscritos
        """
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, match_format
        )
        team_a, team_b = await self._create_teams_and_enrollments(uow, competition, 60, 60)
        por_equipo = match_format.players_per_team()
        request = GenerateMatchesRequestDTO(
            round_id=round_entity.id.value,
            manual_pairings=[
                ManualPairingDTO(
                    team_a_player_ids=[u.value for u in team_a[i : i + por_equipo]],
                    team_b_player_ids=[u.value for u in team_b[i : i + por_equipo]],
                )
                for i in range(0, 60, por_equipo)
            ],
        )

        response = await GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        ).execute(request, creator_id)

        assert response.matches_generated == partidos
        jugadores = {
            p.user_id
            for m in await uow.matches.find_by_round(round_entity.id)
            for p in (*m.team_a_players, *m.team_b_players)
        }
        assert jugadores == set(team_a) | set(team_b)

    async def test_should_generate_fourball_matches_auto(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que se generan partidos FOURBALL automaticamente.

        Given: Competicion CLOSED con ronda FOURBALL y equipos 4v4
        When: Se generan partidos AUTO en modo SCRATCH FOURBALL
        Then: Se crean 2 partidos (2 jugadores por equipo por partido)
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.FOURBALL
        )
        await self._create_teams_and_enrollments(uow, competition, 4, 4)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act
        response = await use_case.execute(request, creator_id)

        # Assert
        assert response.matches_generated == 2
        assert response.round_status == "SCHEDULED"

    async def test_should_generate_matches_scratch_mode(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que en modo SCRATCH todos los playing_handicap son 0.

        Given: Competicion SCRATCH con ronda SINGLES y equipos 2v2
        When: Se generan partidos automaticamente
        Then: Todos los jugadores tienen playing_handicap=0
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments(uow, competition, 2, 2)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act
        await use_case.execute(request, creator_id)

        # Assert
        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 2
        for m in matches:
            for p in m.team_a_players:
                assert p.playing_handicap == 0
            for p in m.team_b_players:
                assert p.playing_handicap == 0

    @pytest.mark.parametrize(
        "match_format", [MatchFormat.SINGLES, MatchFormat.FOURBALL, MatchFormat.FOURSOMES]
    )
    async def test_scratch_guarda_el_genero_de_la_barra_de_cada_jugador(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo, match_format
    ):
        """
        GIVEN: Una Ryder SCRATCH en un campo con amarillas de hombre (como las de la RFEG)
        WHEN: Se generan los partidos
        THEN: Cada jugador guarda su barra con su género, y sigue jugando sin golpes
              (con el género, el mapa del hoyo le asigna sus muestras; FE #880)
        """
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, match_format
        )
        await self._create_teams_and_enrollments(uow, competition, 2, 2)
        gc_repo.find_by_id = AsyncMock(
            return_value=self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        )
        user_repo.find_by_id = AsyncMock(side_effect=lambda uid: self._build_mock_user(uid, 15.0))
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )

        await use_case.execute(
            GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id
        )

        jugadores = [
            p
            for m in await uow.matches.find_by_round(round_entity.id)
            for p in (*m.team_a_players, *m.team_b_players)
        ]
        assert jugadores
        assert {(p.tee_color, p.tee_gender) for p in jugadores} == {(TeeColor.YELLOW, Gender.MALE)}
        assert all(p.playing_handicap == 0 and list(p.strokes_received) == [] for p in jugadores)
        # Del perfil solo se lee el género: el hándicap no cuenta en SCRATCH
        assert {p.player_handicap for p in jugadores} == {Decimal("0")}

    async def test_scratch_no_refresca_el_handicap_de_la_rfeg(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        """
        GIVEN: Una Ryder SCRATCH, con campo y jugadores federados en España
        WHEN: Se generan los partidos (se leen los jugadores por su género)
        THEN: No se consulta la RFEG: el hándicap no cuenta
        """
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments(uow, competition, 1, 1)
        gc_repo.find_by_id = AsyncMock(return_value=self._build_mock_golf_course())
        user_repo.find_by_id = AsyncMock(
            side_effect=lambda uid: self._build_mock_user(uid, 15.0, country_code="ES")
        )
        handicap_service = AsyncMock()
        use_case = GenerateMatchesUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
            handicap_service=handicap_service,
        )

        await use_case.execute(
            GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id
        )

        handicap_service.search_handicap.assert_not_called()

    @pytest.mark.parametrize(
        "match_format", [MatchFormat.SINGLES, MatchFormat.FOURBALL, MatchFormat.FOURSOMES]
    )
    async def test_scratch_una_barra_sin_valorar_con_tarjeta_da_su_genero(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo, match_format
    ):
        """
        GIVEN: Una Ryder SCRATCH en un campo cuyas amarillas de hombre traen
               tarjeta pero no valoración
        WHEN: Se generan los partidos
        THEN: Cada uno guarda su barra con su género (P12 de stroke play)
        """
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, match_format
        )
        await self._create_teams_and_enrollments(uow, competition, 2, 2)
        campo = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        barra = campo.tees[0]
        barra.slope_rating = 10  # fuera de rango: no se puede valorar
        barra.holes = campo.reference_card
        barra.par_total = sum(h.par for h in campo.reference_card)
        gc_repo.find_by_id = AsyncMock(return_value=campo)
        user_repo.find_by_id = AsyncMock(side_effect=lambda uid: self._build_mock_user(uid, 15.0))
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )

        await use_case.execute(
            GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id
        )

        jugadores = [
            p
            for m in await uow.matches.find_by_round(round_entity.id)
            for p in (*m.team_a_players, *m.team_b_players)
        ]
        assert jugadores
        assert {p.tee_gender for p in jugadores} == {Gender.MALE}

    async def test_scratch_sin_campo_genera_igual_y_sin_genero(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        """
        GIVEN: Una Ryder SCRATCH cuyo campo no se encuentra
        WHEN: Se generan los partidos
        THEN: Se generan igual, con la barra sin género (como hasta ahora)
        """
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments(uow, competition, 2, 2)
        user_repo.find_by_id = AsyncMock(side_effect=lambda uid: self._build_mock_user(uid, 15.0))
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )

        await use_case.execute(
            GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id
        )

        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 2
        assert {p.tee_gender for m in matches for p in m.team_a_players} == {None}

    async def test_should_generate_manual_pairings(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que se generan partidos con emparejamientos manuales.

        Given: Competicion CLOSED con ronda PENDING_MATCHES y equipos 2v2
        When: Se generan partidos con manual_pairings especificos
        Then: Se crea 1 partido con los jugadores indicados
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        team_a, team_b = await self._create_teams_and_enrollments(uow, competition, 2, 2)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(
            round_id=round_entity.id.value,
            manual_pairings=[
                ManualPairingDTO(
                    team_a_player_ids=[team_a[0].value],
                    team_b_player_ids=[team_b[0].value],
                )
            ],
        )

        # Act
        response = await use_case.execute(request, creator_id)

        # Assert
        assert response.matches_generated == 1
        assert response.round_status == "SCHEDULED"

        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 1
        assert matches[0].team_a_players[0].user_id == team_a[0]
        assert matches[0].team_b_players[0].user_id == team_b[0]

    async def test_should_fail_when_round_not_found(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que se lanza error cuando la ronda no existe.

        Given: Un ID de ronda que no existe en el repositorio
        When: Se intenta generar partidos
        Then: Se lanza RoundNotFoundError
        """
        # Arrange
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=uuid4())

        # Act & Assert
        with pytest.raises(RoundNotFoundError):
            await use_case.execute(request, creator_id)

    async def test_should_fail_when_not_creator(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que solo el creador puede generar partidos.

        Given: Una competicion CLOSED con ronda PENDING_MATCHES
        When: Un usuario que no es el creador intenta generar partidos
        Then: Se lanza NotCompetitionCreatorError
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(uow, competition, golf_course_id)

        other_user_id = UserId(uuid4())
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act & Assert
        with pytest.raises(NotCompetitionCreatorError):
            await use_case.execute(request, other_user_id)

    async def test_should_fail_when_round_not_pending_matches(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que la ronda debe estar en PENDING_MATCHES.

        Given: Una ronda en estado PENDING_TEAMS (no se llamo mark_teams_assigned)
        When: Se intenta generar partidos
        Then: Se lanza RoundNotPendingMatchesError
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)

        # Crear ronda sin llamar mark_teams_assigned (queda en PENDING_TEAMS)
        round_entity = Round.create(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            match_format=MatchFormat.SINGLES,
        )
        async with uow:
            await uow.rounds.add(round_entity)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act & Assert
        with pytest.raises(RoundNotPendingMatchesError):
            await use_case.execute(request, creator_id)

    async def test_should_fail_when_no_team_assignment(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que se lanza error cuando no hay asignacion de equipos.

        Given: Competicion CLOSED con ronda PENDING_MATCHES pero sin team assignment
        When: Se intenta generar partidos
        Then: Se lanza NoTeamAssignmentError
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(uow, competition, golf_course_id)
        # No se crea team assignment

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act & Assert
        with pytest.raises(NoTeamAssignmentError):
            await use_case.execute(request, creator_id)

    async def test_should_fail_when_insufficient_players(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que se lanza error cuando no hay suficientes jugadores para el formato.

        Given: Competicion con ronda FOURBALL pero equipos de solo 1 jugador
        When: Se intenta generar partidos (FOURBALL necesita 2 por equipo)
        Then: Se lanza InsufficientPlayersError
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.FOURBALL
        )
        # Solo 1 jugador por equipo (FOURBALL necesita 2)
        await self._create_teams_and_enrollments(uow, competition, 1, 1)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act & Assert
        with pytest.raises(InsufficientPlayersError):
            await use_case.execute(request, creator_id)

    async def test_should_regenerate_matches(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que al regenerar partidos se reemplazan los anteriores.

        Given: Ronda con partidos ya generados (estado SCHEDULED)
        When: Se vuelve a generar partidos (ronda vuelve a PENDING_MATCHES)
        Then: Los partidos antiguos se eliminan y se crean nuevos sin duplicados
        """
        # Arrange
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments(uow, competition, 2, 2)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Primera generacion
        response1 = await use_case.execute(request, creator_id)
        assert response1.matches_generated == 2

        first_matches = await uow.matches.find_by_round(round_entity.id)
        first_match_ids = {m.id for m in first_matches}
        assert len(first_match_ids) == 2

        # Volver la ronda a PENDING_MATCHES para regenerar
        # (test-only direct mutation to simulate re-generation scenario)
        round_entity._status = RoundStatus.PENDING_MATCHES
        async with uow:
            await uow.rounds.update(round_entity)

        # Segunda generacion
        response2 = await use_case.execute(request, creator_id)
        assert response2.matches_generated == 2
        assert response2.round_status == "SCHEDULED"

        # Verificar que no hay duplicados
        final_matches = await uow.matches.find_by_round(round_entity.id)
        assert len(final_matches) == 2

        # Verificar que los IDs son diferentes (nuevos partidos)
        final_match_ids = {m.id for m in final_matches}
        assert first_match_ids.isdisjoint(final_match_ids)

    # =========================================================================
    # HANDICAP MODE TESTS
    # =========================================================================

    async def _create_handicap_competition(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
    ) -> Competition:
        """
        Helper que crea una competicion HANDICAP en estado CLOSED.

        Returns:
            Competition en estado CLOSED con play_mode=HANDICAP.
        """
        competition = Competition.create(
            id=CompetitionId(uuid4()),
            creator_id=creator_id,
            name=CompetitionName("Handicap Competition"),
            dates=DateRange(start_date=date(2026, 6, 1), end_date=date(2026, 6, 3)),
            location=Location(main_country=CountryCode("ES")),
            play_mode=PlayMode.HANDICAP,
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

    def _build_mock_golf_course(
        self,
        tee_configs: list[tuple[TeeColor, Gender | None]] | None = None,
    ) -> MagicMock:
        """
        Helper que construye un mock de GolfCourse con tees y 18 holes.

        Args:
            tee_configs: List of (category, gender) tuples for tees.
                Defaults to [(AMATEUR, Gender.MALE)].

        Returns:
            Mock de GolfCourse con tees y holes configurados.
        """
        if tee_configs is None:
            tee_configs = [(TeeColor.YELLOW, Gender.MALE)]

        # Crear tees mock
        tees = []
        for cat, gender in tee_configs:
            tee = MagicMock()
            tee.color = cat
            tee.gender = gender
            tee.course_rating = Decimal("71.2")
            tee.slope_rating = 128
            tees.append(tee)

        # Crear 18 holes mock con pars y stroke indices
        holes = []
        pars = [4, 3, 5, 4, 4, 3, 4, 5, 4, 4, 3, 5, 4, 4, 3, 4, 5, 4]
        for i in range(1, 19):
            hole = MagicMock()
            hole.number = i
            hole.par = pars[i - 1]
            hole.stroke_index = i  # stroke_index 1-18 in order
            holes.append(hole)

        golf_course = MagicMock()
        golf_course.tees = tees
        golf_course.reference_card = holes

        return golf_course

    def _build_mock_user(
        self,
        user_id: UserId,
        handicap_value: float,
        gender: Gender | None = Gender.MALE,
        country_code: str | None = None,
        handicap_updated_at=None,
    ) -> MagicMock:
        """
        Helper que construye un mock de User con un handicap y genero.

        Args:
            user_id: ID del usuario.
            handicap_value: Valor del handicap.
            gender: Genero del usuario (default: MALE).
            country_code: Codigo de pais ISO (default: None -> country_code=None).
            handicap_updated_at: Fecha de ultima actualizacion del handicap (HM-1a).

        Returns:
            Mock de User con handicap y gender configurados.
        """
        user = MagicMock()
        user.id = user_id
        user.rfeg_licence = None
        user.handicap = Handicap(handicap_value)
        user.gender = gender
        user.country_code = CountryCode(country_code) if country_code else None
        user.handicap_updated_at = handicap_updated_at
        user.get_full_name.return_value = "Test Player"
        return user

    async def _create_teams_and_enrollments_with_tees(
        self,
        uow: InMemoryUnitOfWork,
        competition: Competition,
        team_a_size: int = 2,
        team_b_size: int = 2,
        tee_color: TeeColor = TeeColor.YELLOW,
    ) -> tuple[list[UserId], list[UserId]]:
        """
        Helper que crea equipos y enrollments con tee_color asignado.

        Returns:
            Tupla con (team_a_player_ids, team_b_player_ids).
        """
        team_a = [UserId(uuid4()) for _ in range(team_a_size)]
        team_b = [UserId(uuid4()) for _ in range(team_b_size)]

        # Crear team assignment entity
        team_assignment = TeamAssignmentEntity.create(
            competition_id=competition.id,
            mode=TeamAssignmentMode.MANUAL,
            team_a_player_ids=team_a,
            team_b_player_ids=team_b,
        )
        async with uow:
            await uow.team_assignments.add(team_assignment)

        # Crear enrollments aprobados con tee_color
        for uid in team_a + team_b:
            enrollment = Enrollment(
                id=EnrollmentId.generate(),
                competition_id=competition.id,
                user_id=uid,
                status=EnrollmentStatus.APPROVED,
                tee_color=tee_color,
            )
            async with uow:
                await uow.enrollments.add(enrollment)

        return team_a, team_b

    async def test_should_generate_matches_handicap_mode(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que en modo HANDICAP se calculan playing_handicap usando metodo diferencial WHS.

        Given: Competicion HANDICAP, jugadores con mismo handicap (HI=15)
        When: Se generan partidos SINGLES automaticamente
        Then: Ambos jugadores tienen playing_handicap > 0 (PH individual para display),
              pero ninguno recibe golpes (diferencial = 0 cuando PHs son iguales).
        """
        # Arrange
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 2, 2, TeeColor.YELLOW)

        # Mock golf course con tee AMATEUR + MALE
        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        # Todos los jugadores con el mismo handicap → diferencial = 0
        async def mock_find_user(uid):
            return self._build_mock_user(uid, 15.0)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act
        response = await use_case.execute(request, creator_id)

        # Assert
        assert response.matches_generated == 2
        assert response.round_status == "SCHEDULED"

        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 2
        for m in matches:
            # PH individual se conserva para display aunque diferencial sea 0
            for p in (*m.team_a_players, *m.team_b_players):
                assert p.playing_handicap > 0, (
                    "HANDICAP mode should produce non-zero playing_handicap"
                )
            # Igual PH → diferencial = 0 → nadie recibe golpes (WHS match play correcto)
            total_strokes = sum(
                len(p.strokes_received) for p in (*m.team_a_players, *m.team_b_players)
            )
            assert total_strokes == 0, "Equal PHs → differential = 0 → no strokes for either player"

    async def test_singles_differential_strokes_only_higher_ph_receives(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica el método diferencial WHS para SINGLES match play.

        Given: Jugador A con HI=18 (PH alto) vs jugador B con HI=9 (PH bajo),
               campo par 72, slope 113, course_rating 72.0 (CH = HI), allowance 100%
        When: Se genera el partido SINGLES
        Then: Solo el jugador con mayor PH recibe golpes (la diferencia).
              El jugador con menor PH no recibe ningún golpe.
              El numero de golpes del jugador A = PH_A - PH_B
        """
        # Arrange
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        team_a_ids, team_b_ids = await self._create_teams_and_enrollments_with_tees(
            uow, competition, 1, 1, TeeColor.YELLOW
        )

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        # A tiene HI=18, B tiene HI=9 → diferencial = 9 golpes para A
        handicap_by_uid = {
            str(team_a_ids[0].value): 18.0,
            str(team_b_ids[0].value): 9.0,
        }

        async def mock_find_user(uid):
            hc = handicap_by_uid.get(str(uid.value), 0.0)
            return self._build_mock_user(uid, hc, Gender.MALE)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act
        response = await use_case.execute(request, creator_id)

        # Assert
        assert response.matches_generated == 1
        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 1
        m = matches[0]

        player_a = m.team_a_players[0]
        player_b = m.team_b_players[0]

        # PH individuales se conservan para display
        assert player_a.playing_handicap > player_b.playing_handicap

        # Solo el jugador con mayor PH recibe golpes (el diferencial)
        diff = player_a.playing_handicap - player_b.playing_handicap
        assert len(player_a.strokes_received) == diff, (
            "Higher-PH player should receive exactly (PH_A - PH_B) strokes"
        )
        assert len(player_b.strokes_received) == 0, (
            "Lower-PH player must receive 0 strokes in WHS match play"
        )

        # Los golpes caen en los hoyos con menor stroke index (más difíciles)
        # El campo de mock tiene SI 1..18, por lo que los primeros `diff` hoyos reciben golpe
        expected_holes = list(range(1, diff + 1))
        assert sorted(player_a.strokes_received) == expected_holes, (
            "Strokes must fall on the hardest holes (lowest SI first)"
        )

    async def test_singles_differential_strokes_only_higher_ph_receives_reversed(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica el método diferencial WHS para SINGLES con los handicaps invertidos.

        Given: Jugador A con HI=9 (PH bajo) vs jugador B con HI=18 (PH alto),
               campo par 72, slope 113, course_rating 72.0 (CH = HI), allowance 100%
        When: Se genera el partido SINGLES
        Then: Solo el jugador con mayor PH (B) recibe golpes (la diferencia).
              El jugador con menor PH (A) no recibe ningún golpe.
              El numero de golpes del jugador B = PH_B - PH_A
        """
        # Arrange
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        team_a_ids, team_b_ids = await self._create_teams_and_enrollments_with_tees(
            uow, competition, 1, 1, TeeColor.YELLOW
        )

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        # A tiene HI=9, B tiene HI=18 → diferencial = 9 golpes para B
        handicap_by_uid = {
            str(team_a_ids[0].value): 9.0,
            str(team_b_ids[0].value): 18.0,
        }

        async def mock_find_user(uid):
            hc = handicap_by_uid.get(str(uid.value), 0.0)
            return self._build_mock_user(uid, hc, Gender.MALE)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act
        response = await use_case.execute(request, creator_id)

        # Assert
        assert response.matches_generated == 1
        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 1
        m = matches[0]

        player_a = m.team_a_players[0]
        player_b = m.team_b_players[0]

        # PH individuales: B tiene mayor PH
        assert player_b.playing_handicap > player_a.playing_handicap

        # Solo el jugador con mayor PH (B) recibe golpes (el diferencial)
        diff = player_b.playing_handicap - player_a.playing_handicap
        assert len(player_b.strokes_received) == diff, (
            "Higher-PH player (B) should receive exactly (PH_B - PH_A) strokes"
        )
        assert len(player_a.strokes_received) == 0, (
            "Lower-PH player (A) must receive 0 strokes in WHS match play"
        )

        # Los golpes caen en los hoyos con menor stroke index (más difíciles)
        expected_holes = list(range(1, diff + 1))
        assert sorted(player_b.strokes_received) == expected_holes, (
            "Strokes must fall on the hardest holes (lowest SI first)"
        )

    async def test_should_use_custom_handicap_over_user_handicap(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que custom_handicap del enrollment tiene prioridad sobre user.handicap.

        Given: Jugador con handicap 15.0 pero custom_handicap 10.0 en su enrollment
        When: Se generan partidos en modo HANDICAP
        Then: El playing_handicap se calcula con el custom_handicap (10.0), no el user handicap (15.0)
        """
        # Arrange
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )

        # Crear equipos manualmente para controlar enrollments
        player_a = UserId(uuid4())
        player_b = UserId(uuid4())

        team_assignment = TeamAssignmentEntity.create(
            competition_id=competition.id,
            mode=TeamAssignmentMode.MANUAL,
            team_a_player_ids=[player_a],
            team_b_player_ids=[player_b],
        )
        async with uow:
            await uow.team_assignments.add(team_assignment)

        # Player A: custom_handicap=10.0, user handicap=15.0
        enrollment_a = Enrollment(
            id=EnrollmentId.generate(),
            competition_id=competition.id,
            user_id=player_a,
            status=EnrollmentStatus.APPROVED,
            tee_color=TeeColor.YELLOW,
        )
        enrollment_a.set_custom_handicap(Decimal("10.0"))
        async with uow:
            await uow.enrollments.add(enrollment_a)

        # Player B: no custom_handicap, user handicap=15.0
        enrollment_b = Enrollment(
            id=EnrollmentId.generate(),
            competition_id=competition.id,
            user_id=player_b,
            status=EnrollmentStatus.APPROVED,
            tee_color=TeeColor.YELLOW,
        )
        async with uow:
            await uow.enrollments.add(enrollment_b)

        # Mock golf course
        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        # Mock user_repo: both users have handicap 15.0, gender MALE
        async def mock_find_user(uid):
            return self._build_mock_user(uid, 15.0, Gender.MALE)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act
        await use_case.execute(request, creator_id)

        # Assert
        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 1

        # Player A (custom_handicap=10.0) should have different PH than Player B (user handicap=15.0)
        match = matches[0]
        player_a_match = match.team_a_players[0]
        player_b_match = match.team_b_players[0]

        # With HI=10.0, CR=71.2, SR=128, Par=72 (sum of pars=72), allowance=100% (SINGLES default):
        # CH = 10.0 * (128/113) + (71.2 - 72) = 11.327... - 0.8 = 10.527...
        # PH = round(10.527...) = 11
        assert player_a_match.playing_handicap == 11

        # With HI=15.0, CR=71.2, SR=128, Par=72, allowance=100%:
        # CH = 15.0 * (128/113) + (71.2 - 72) = 16.991... - 0.8 = 16.191...
        # PH = round(16.191...) = 16
        assert player_b_match.playing_handicap == 16

        # Player A must have fewer strokes_received than Player B
        assert len(player_a_match.strokes_received) < len(player_b_match.strokes_received)

    async def test_should_raise_tee_color_not_found(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que se lanza TeeColorNotFoundError cuando el tee del jugador no existe en el campo.

        Given: Jugador con tee_color CHAMPIONSHIP pero campo solo tiene AMATEUR tee
        When: Se generan partidos en modo HANDICAP
        Then: Se lanza TeeColorNotFoundError
        """
        # Arrange
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )

        # Crear equipos con tee_color que NO esta en el campo
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1, TeeColor.WHITE)

        # Mock golf course con SOLO AMATEUR+MALE (no CHAMPIONSHIP)
        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        # Mock user_repo
        async def mock_find_user(uid):
            return self._build_mock_user(uid, 12.0, Gender.MALE)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act & Assert
        with pytest.raises(TeeColorNotFoundError):
            await use_case.execute(request, creator_id)

    async def test_should_raise_when_no_golf_course_in_handicap_mode(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que se lanza ValueError cuando no hay campo de golf en modo HANDICAP.

        Given: Competicion HANDICAP sin campo de golf asociado (gc_repo retorna None)
        When: Se generan partidos
        Then: Se lanza ValueError con mensaje sobre requerir un campo de golf
        """
        # Arrange
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1)

        # gc_repo.find_by_id retorna None (no hay campo de golf)
        gc_repo.find_by_id = AsyncMock(return_value=None)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act & Assert
        with pytest.raises(ValueError, match="campo de golf"):
            await use_case.execute(request, creator_id)

    # ==================== El reintento a mano apunta el motivo (BE #360) ====================
    #
    # Al abrir los sobres el motivo queda en la sesión y la pantalla lo cuenta
    # en su idioma. El reintento a mano («Generar») lo apunta igual: si no, la
    # tarjeta seguía enseñando el motivo de antes y el fallo nuevo solo llegaba
    # como una frase en español

    async def _motivo(self, uow, round_entity):
        async with uow:
            ronda = await uow.rounds.find_by_id(round_entity.id)
        return ronda.match_generation_block

    async def test_r1_sin_barras_apunta_a_quien_le_falta_que(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1, TeeColor.WHITE)
        gc_repo.find_by_id = AsyncMock(
            return_value=self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        )

        async def mock_find_user(uid):
            return self._build_mock_user(uid, 12.0, Gender.MALE)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )

        # La excepción de siempre, para no cambiarle nada a quien la captura
        with pytest.raises(TeeColorNotFoundError) as fallo:
            await use_case.execute(
                GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id
            )
        # Confirmado: la excepción sale DESPUÉS de cerrar la transacción. Antes de
        # leer el motivo, que abre su propia transacción
        assert uow.committed is True

        motivo = await self._motivo(uow, round_entity)
        assert motivo.reason == PLAYERS_WITHOUT_TEE
        assert {(p.missing, p.tee_color) for p in motivo.players} == {(MISSING_TEE_COLOR, "WHITE")}
        assert len(motivo.players) == 2
        assert motivo.at is not None
        # Y la excepción lleva el MISMO, para que la respuesta no calcule otro
        assert motivo_apuntado(fallo.value) == motivo

    async def test_r2_sin_equipos(self, uow, creator_id, golf_course_id, gc_repo, user_repo):
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(uow, competition, golf_course_id)
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )

        with pytest.raises(NoTeamAssignmentError):
            await use_case.execute(
                GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id
            )
        # Confirmado: la excepción sale DESPUÉS de cerrar la transacción. Antes de
        # leer el motivo, que abre su propia transacción
        assert uow.committed is True

        assert (await self._motivo(uow, round_entity)).reason == NO_TEAMS

    async def test_r3_sin_jugadores_suficientes(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.FOURBALL
        )
        await self._create_teams_and_enrollments(uow, competition, 1, 1)
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )

        with pytest.raises(InsufficientPlayersError):
            await use_case.execute(
                GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id
            )
        # Confirmado: la excepción sale DESPUÉS de cerrar la transacción. Antes de
        # leer el motivo, que abre su propia transacción
        assert uow.committed is True

        assert (await self._motivo(uow, round_entity)).reason == NOT_ENOUGH_PLAYERS

    async def test_r4_sin_campo_en_modo_handicap(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1)
        gc_repo.find_by_id = AsyncMock(return_value=None)
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )

        with pytest.raises(ValueError, match="campo de golf"):
            await use_case.execute(
                GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id
            )
        # Confirmado: la excepción sale DESPUÉS de cerrar la transacción. Antes de
        # leer el motivo, que abre su propia transacción
        assert uow.committed is True

        assert (await self._motivo(uow, round_entity)).reason == NO_GOLF_COURSE

    async def test_r5_al_regenerar_desde_el_script_no_se_apunta_nada(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        """El script rehace sesiones ya montadas: un fallo ahí se deshace entero."""
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(uow, competition, golf_course_id)
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )

        with pytest.raises(NoTeamAssignmentError):
            await use_case.execute(
                GenerateMatchesRequestDTO(round_id=round_entity.id.value),
                creator_id,
                allow_regeneration=True,
            )

        assert await self._motivo(uow, round_entity) is None

    async def test_r6_un_fallo_inesperado_no_se_disfraza_de_motivo(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        """Con alguien pulsando, lo inesperado sube como error y se registra."""
        competition = await self._create_closed_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(uow, competition, golf_course_id)
        await self._create_teams_and_enrollments(uow, competition, 1, 1)
        gc_repo.find_by_id = AsyncMock(side_effect=RuntimeError("se cayó la base de datos"))
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )

        with pytest.raises(RuntimeError):
            await use_case.execute(
                GenerateMatchesRequestDTO(round_id=round_entity.id.value), creator_id
            )

        assert await self._motivo(uow, round_entity) is None

    async def test_max_playing_handicap_is_applied_in_singles(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que max_playing_handicap se aplica al generar partidos SINGLES.

        Given: Competicion HANDICAP con max_playing_handicap=5, jugadores HI=36
        When: Se generan partidos SINGLES
        Then: playing_handicap de todos los jugadores <= 5
        """
        # Arrange: competition con max_playing_handicap=5
        competition = Competition.create(
            id=CompetitionId(uuid4()),
            creator_id=creator_id,
            name=CompetitionName("Cap Competition"),
            dates=DateRange(start_date=date(2026, 6, 1), end_date=date(2026, 6, 3)),
            location=Location(main_country=CountryCode("ES")),
            play_mode=PlayMode.HANDICAP,
            max_players=24,
            team_assignment=TeamAssignment.MANUAL,
            team_1_name="Team A",
            team_2_name="Team B",
            max_playing_handicap=5,
        )
        competition.activate()
        competition.close_enrollments()
        async with uow:
            await uow.competitions.add(competition)

        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1)

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        # HI=36 → PH sin cap sería ~36, con cap=5 debe quedar en 5
        async def mock_find_user(uid):
            return self._build_mock_user(uid, 36.0, Gender.MALE)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        # Act
        await use_case.execute(request, creator_id)

        # Assert: playing_handicap individual no supera el cap
        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 1
        for p in (*matches[0].team_a_players, *matches[0].team_b_players):
            assert p.playing_handicap <= 5

    async def test_max_playing_handicap_is_applied_in_fourball(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que max_playing_handicap se aplica al generar partidos FOURBALL.

        Given: Competicion HANDICAP con max_playing_handicap=3, HI dispares entre los 4
               jugadores (36 vs 0), de forma que el metodo diferencial WHS produzca un
               PH > 3 para el jugador de mayor HI antes de aplicar el cap
        When: Se generan partidos FOURBALL
        Then: playing_handicap de todos los jugadores <= 3, y el jugador de mayor HI
              queda exactamente en 3 (confirma que el cap realmente actuo, no que el
              diferencial ya diera <=3 por si solo)
        """
        competition = Competition.create(
            id=CompetitionId(uuid4()),
            creator_id=creator_id,
            name=CompetitionName("Cap Fourball"),
            dates=DateRange(start_date=date(2026, 6, 1), end_date=date(2026, 6, 3)),
            location=Location(main_country=CountryCode("ES")),
            play_mode=PlayMode.HANDICAP,
            max_players=24,
            team_assignment=TeamAssignment.MANUAL,
            team_1_name="Team A",
            team_2_name="Team B",
            max_playing_handicap=3,
        )
        competition.activate()
        competition.close_enrollments()
        async with uow:
            await uow.competitions.add(competition)

        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.FOURBALL
        )
        team_a_ids, _team_b_ids = await self._create_teams_and_enrollments_with_tees(
            uow, competition, 2, 2
        )
        high_hi_uid = team_a_ids[0]

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        async def mock_find_user(uid):
            hi = 36.0 if uid == high_hi_uid else 0.0
            return self._build_mock_user(uid, hi, Gender.MALE)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        await use_case.execute(request, creator_id)

        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 1
        all_players = (*matches[0].team_a_players, *matches[0].team_b_players)
        for p in all_players:
            assert p.playing_handicap <= 3

        high_hi_player = next(p for p in all_players if p.user_id == high_hi_uid)
        assert high_hi_player.playing_handicap == 3

    async def test_max_playing_handicap_is_applied_in_foursomes(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        Verifica que max_playing_handicap se aplica al generar partidos FOURSOMES.

        Given: Competicion HANDICAP con max_playing_handicap=3, equipo A con HI=36
               en ambos jugadores y equipo B con HI=0, de forma que el metodo
               diferencial WHS por equipos produzca un PH > 3 para el equipo A
               antes de aplicar el cap
        When: Se generan partidos FOURSOMES
        Then: playing_handicap de todos los jugadores <= 3, y el equipo A (mayor CH
              promedio) queda exactamente en 3 (confirma que el cap realmente actuo)
        """
        competition = Competition.create(
            id=CompetitionId(uuid4()),
            creator_id=creator_id,
            name=CompetitionName("Cap Foursomes"),
            dates=DateRange(start_date=date(2026, 6, 1), end_date=date(2026, 6, 3)),
            location=Location(main_country=CountryCode("ES")),
            play_mode=PlayMode.HANDICAP,
            max_players=24,
            team_assignment=TeamAssignment.MANUAL,
            team_1_name="Team A",
            team_2_name="Team B",
            max_playing_handicap=3,
        )
        competition.activate()
        competition.close_enrollments()
        async with uow:
            await uow.competitions.add(competition)

        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.FOURSOMES
        )
        team_a_ids, _team_b_ids = await self._create_teams_and_enrollments_with_tees(
            uow, competition, 2, 2
        )
        high_hi_uids = set(team_a_ids)

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        async def mock_find_user(uid):
            hi = 36.0 if uid in high_hi_uids else 0.0
            return self._build_mock_user(uid, hi, Gender.MALE)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        await use_case.execute(request, creator_id)

        matches = await uow.matches.find_by_round(round_entity.id)
        assert len(matches) == 1
        all_players = (*matches[0].team_a_players, *matches[0].team_b_players)
        for p in all_players:
            assert p.playing_handicap <= 3

        high_hi_players = [p for p in all_players if p.user_id in high_hi_uids]
        assert all(p.playing_handicap == 3 for p in high_hi_players)

    # =========================================================================
    # HM-1b: PLAYER_HANDICAP SNAPSHOT TESTS
    # =========================================================================

    async def test_player_handicap_snapshot_is_stored_in_generated_match(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        HM-1b: el HI usado para calcular el playing_handicap se guarda como snapshot.

        Given: Jugadores con HI=15.0 (sin RFEG, sin custom_handicap)
        When: Se generan partidos en modo HANDICAP
        Then: Cada MatchPlayer.player_handicap == Decimal("15.0")
        """
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1)

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        async def mock_find_user(uid):
            return self._build_mock_user(uid, 15.0)

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        await use_case.execute(request, creator_id)

        matches = await uow.matches.find_by_round(round_entity.id)
        for p in (*matches[0].team_a_players, *matches[0].team_b_players):
            assert p.player_handicap == Decimal("15.0")

    # =========================================================================
    # HM-1a: RFEG AUTO-REFRESH TESTS
    # =========================================================================

    async def test_rfeg_refresh_updates_handicap_and_flows_into_player_handicap(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        HM-1a: refresca el HI vía RFEG para jugadores ES sin hándicap personalizado.

        Given: Jugador ES sin custom_handicap, RFEG devuelve un HI nuevo (12.3)
        When: Se generan partidos
        Then: user.update_handicap() se invoca con el valor de RFEG, se persiste vía
              save(), y el nuevo valor queda reflejado en player_handicap del partido.
        """
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1)

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        mock_user = self._build_mock_user(UserId.generate(), 15.0, country_code="ES")
        mock_user.update_handicap.side_effect = lambda v: setattr(
            mock_user, "handicap", Handicap(v)
        )
        user_repo.find_by_id = AsyncMock(return_value=mock_user)

        handicap_service = AsyncMock()
        handicap_service.search_handicap = AsyncMock(return_value=12.3)

        use_case = GenerateMatchesUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
            handicap_service=handicap_service,
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        await use_case.execute(request, creator_id)

        handicap_service.search_handicap.assert_called_with("Test Player")
        mock_user.update_handicap.assert_called_with(12.3)
        assert user_repo.save.await_count >= 1

        matches = await uow.matches.find_by_round(round_entity.id)
        for p in (*matches[0].team_a_players, *matches[0].team_b_players):
            assert p.player_handicap == Decimal("12.3")

    async def test_rfeg_refresh_skipped_for_player_with_custom_handicap(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        HM-1a: no se refresca vía RFEG si el jugador tiene custom_handicap en su enrollment.

        Given: Jugador ES con custom_handicap definido en su enrollment
        When: Se generan partidos
        Then: handicap_service.search_handicap no se invoca para ese jugador
        """
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )

        player_a = UserId(uuid4())
        player_b = UserId(uuid4())
        team_assignment = TeamAssignmentEntity.create(
            competition_id=competition.id,
            mode=TeamAssignmentMode.MANUAL,
            team_a_player_ids=[player_a],
            team_b_player_ids=[player_b],
        )
        async with uow:
            await uow.team_assignments.add(team_assignment)

        enrollment_a = Enrollment(
            id=EnrollmentId.generate(),
            competition_id=competition.id,
            user_id=player_a,
            status=EnrollmentStatus.APPROVED,
            tee_color=TeeColor.YELLOW,
        )
        enrollment_a.set_custom_handicap(Decimal("10.0"))
        enrollment_b = Enrollment(
            id=EnrollmentId.generate(),
            competition_id=competition.id,
            user_id=player_b,
            status=EnrollmentStatus.APPROVED,
            tee_color=TeeColor.YELLOW,
        )
        async with uow:
            await uow.enrollments.add(enrollment_a)
            await uow.enrollments.add(enrollment_b)

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        async def mock_find_user(uid):
            return self._build_mock_user(uid, 15.0, country_code="ES")

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        handicap_service = AsyncMock()
        handicap_service.search_handicap = AsyncMock(return_value=5.0)

        use_case = GenerateMatchesUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
            handicap_service=handicap_service,
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        await use_case.execute(request, creator_id)

        # Solo player_b (sin custom_handicap) dispara el refresco RFEG
        handicap_service.search_handicap.assert_called_once_with("Test Player")

    async def test_rfeg_refresh_skipped_for_non_es_player(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        HM-1a: no se refresca vía RFEG si el jugador no es de España.

        Given: Jugador con country_code=FR (no ES), sin custom_handicap
        When: Se generan partidos
        Then: handicap_service.search_handicap no se invoca
        """
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1)

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        async def mock_find_user(uid):
            return self._build_mock_user(uid, 15.0, country_code="FR")

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        handicap_service = AsyncMock()
        handicap_service.search_handicap = AsyncMock(return_value=5.0)

        use_case = GenerateMatchesUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
            handicap_service=handicap_service,
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        await use_case.execute(request, creator_id)

        handicap_service.search_handicap.assert_not_called()

    async def test_rfeg_refresh_skipped_if_already_updated_today(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        HM-1a: no se refresca más de una vez al día (mismo gate que login HM-2c).

        Given: Jugador ES cuyo handicap_updated_at ya es de hoy
        When: Se generan partidos
        Then: handicap_service.search_handicap no se invoca
        """
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1)

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        async def mock_find_user(uid):
            return self._build_mock_user(
                uid, 15.0, country_code="ES", handicap_updated_at=ahora_en_utc()
            )

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        handicap_service = AsyncMock()
        handicap_service.search_handicap = AsyncMock(return_value=5.0)

        use_case = GenerateMatchesUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
            handicap_service=handicap_service,
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        await use_case.execute(request, creator_id)

        handicap_service.search_handicap.assert_not_called()

    async def test_rfeg_refresh_error_is_silently_ignored(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        HM-1a: un error del servicio RFEG no debe bloquear la generación de partidos.

        Given: handicap_service.search_handicap lanza una excepción
        When: Se generan partidos
        Then: Los partidos se generan igualmente, usando el HI existente del usuario
        """
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1)

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        async def mock_find_user(uid):
            return self._build_mock_user(uid, 15.0, country_code="ES")

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        handicap_service = AsyncMock()
        handicap_service.search_handicap = AsyncMock(side_effect=RuntimeError("RFEG down"))

        use_case = GenerateMatchesUseCase(
            uow=uow,
            golf_course_repository=gc_repo,
            user_repository=user_repo,
            handicap_service=handicap_service,
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        response = await use_case.execute(request, creator_id)

        assert response.matches_generated == 1
        matches = await uow.matches.find_by_round(round_entity.id)
        for p in (*matches[0].team_a_players, *matches[0].team_b_players):
            assert p.player_handicap == Decimal("15.0")

    async def test_generate_matches_without_handicap_service_does_not_crash(
        self,
        uow: InMemoryUnitOfWork,
        creator_id: UserId,
        golf_course_id: GolfCourseId,
        gc_repo: AsyncMock,
        user_repo: AsyncMock,
    ):
        """
        HM-1a: handicap_service es opcional (compat con instanciaciones sin este parámetro).

        Given: GenerateMatchesUseCase construido sin handicap_service (default None)
        When: Se generan partidos con un jugador ES sin custom_handicap
        Then: No se lanza ninguna excepción y los partidos se generan normalmente
        """
        competition = await self._create_handicap_competition(uow, creator_id)
        round_entity = await self._create_round_pending_matches(
            uow, competition, golf_course_id, MatchFormat.SINGLES
        )
        await self._create_teams_and_enrollments_with_tees(uow, competition, 1, 1)

        mock_gc = self._build_mock_golf_course([(TeeColor.YELLOW, Gender.MALE)])
        gc_repo.find_by_id = AsyncMock(return_value=mock_gc)

        async def mock_find_user(uid):
            return self._build_mock_user(uid, 15.0, country_code="ES")

        user_repo.find_by_id = AsyncMock(side_effect=mock_find_user)

        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        request = GenerateMatchesRequestDTO(round_id=round_entity.id.value)

        response = await use_case.execute(request, creator_id)

        assert response.matches_generated == 1

    @pytest.mark.asyncio
    async def test_a_tee_window_has_no_matches(
        self, uow, creator_id, golf_course_id, gc_repo, user_repo
    ):
        """Una franja de stroke play se reparte en partidas, nunca en partidos (#251, PR 4)."""
        from datetime import time

        from src.modules.competition.application.use_cases.generate_matches_use_case import (
            RoundNotPendingMatchesError,
        )
        from src.modules.competition.domain.value_objects.hoja_de_salidas import HojaDeSalidas

        competition = await self._create_closed_competition(uow, creator_id)
        franja = Round.create_franja(
            competition_id=competition.id,
            golf_course_id=golf_course_id,
            round_date=date(2026, 6, 1),
            session_type=SessionType.MORNING,
            hoja_de_salidas=HojaDeSalidas(time(9, 0), time(10, 0), 10, 4),
        )
        # Asignar equipos pasa todas las sesiones PENDING_TEAMS a PENDING_MATCHES
        franja.mark_teams_assigned()
        async with uow:
            await uow.rounds.add(franja)
        await self._create_teams_and_enrollments(uow, competition, 2, 2)

        with pytest.raises(RoundNotPendingMatchesError, match="partidas"):
            await GenerateMatchesUseCase(
                uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
            ).execute(GenerateMatchesRequestDTO(round_id=franja.id.value), creator_id)


class TestEmparejadosEnSuEquipo:
    """
    Emparejamientos a mano en la Ryder (tabla del 21 nov 2026, D): cada jugador, en
    el lado de su equipo. Sustituye a lo de la #918, que dejaba emparejar a quien no
    estaba en ningún equipo.

    | Caso                                          | Resultado                          |
    |-----------------------------------------------|------------------------------------|
    | D14 Uno aprobado que no está en ningún equipo | PairingPlayerNotInTeamError, nada  |
    | D15 Uno del equipo A en el lado B             | el mismo error, nada               |
    | D16 Todos en su lado                          | se genera como hoy                 |
    | J1 Uno sin inscripción, emparejado a mano     | 400 NOT_ENOUGH_PLAYERS con quién, antes que los lados; NO se apunta en la sesión |
    """

    async def _montar(self):
        base = TestGenerateMatchesUseCase()
        uow = InMemoryUnitOfWork()
        creator_id = UserId(uuid4())
        competition = await base._create_closed_competition(uow, creator_id)
        round_entity = await base._create_round_pending_matches(
            uow, competition, GolfCourseId(uuid4()), MatchFormat.FOURBALL
        )
        team_a, team_b = await base._create_teams_and_enrollments(uow, competition, 3, 3)
        de_fuera = UserId(uuid4())
        async with uow:
            await uow.enrollments.add(
                Enrollment(
                    id=EnrollmentId.generate(),
                    competition_id=competition.id,
                    user_id=de_fuera,
                    status=EnrollmentStatus.APPROVED,
                )
            )
        gc_repo = AsyncMock()
        gc_repo.find_by_id = AsyncMock(return_value=None)
        user_repo = AsyncMock()
        user_repo.find_by_id = AsyncMock(return_value=None)
        user_repo.lock_for_pairing = AsyncMock(side_effect=set)
        use_case = GenerateMatchesUseCase(
            uow=uow, golf_course_repository=gc_repo, user_repository=user_repo
        )
        return uow, use_case, creator_id, round_entity, team_a, team_b, de_fuera

    @staticmethod
    def _pedir(round_entity, lado_a, lado_b):
        return GenerateMatchesRequestDTO(
            round_id=round_entity.id.value,
            manual_pairings=[
                ManualPairingDTO(
                    team_a_player_ids=[u.value for u in lado_a],
                    team_b_player_ids=[u.value for u in lado_b],
                )
            ],
        )

    async def _nada_generado(self, uow, round_entity):
        assert await uow.matches.find_by_round(round_entity.id) == []
        guardada = await uow.rounds.find_by_id(round_entity.id)
        assert guardada.status == RoundStatus.PENDING_MATCHES
        # Es lo que manda el organizador, no un motivo de la sesión
        assert guardada.match_generation_block is None

    @pytest.mark.parametrize("lado", ["A", "B"])
    async def test_a_player_in_no_team_is_refused_and_nothing_is_generated(self, lado):
        """
        Given una Ryder con equipos 3 contra 3 y una jugadora aprobada sin equipo
        When el organizador la empareja a mano en cualquiera de los dos lados
        Then PairingPlayerNotInTeamError y no se genera nada
        """
        uow, use_case, creator_id, ronda, team_a, team_b, de_fuera = await self._montar()
        lado_a = [team_a[0], de_fuera] if lado == "A" else team_a[:2]
        lado_b = team_b[:2] if lado == "A" else [team_b[0], de_fuera]

        use_case._build_handicap_data = AsyncMock(wraps=use_case._build_handicap_data)

        with pytest.raises(PairingPlayerNotInTeamError):
            await use_case.execute(self._pedir(ronda, lado_a, lado_b), creator_id)
        await self._nada_generado(uow, ronda)
        # Antes de leer hándicaps: ni la RFEG con la competición bloqueada
        use_case._build_handicap_data.assert_not_awaited()

    @pytest.mark.parametrize("cruzado", ["A en el lado B", "B en el lado A"])
    async def test_a_player_on_the_other_team_side_is_refused(self, cruzado):
        """
        Given una Ryder con equipos 3 contra 3
        When el organizador pone a uno del equipo A en el lado del B (el lado A,
            bien), o a uno del B en el lado del A (el B, bien)
        Then PairingPlayerNotInTeamError y no se genera nada
        """
        uow, use_case, creator_id, ronda, team_a, team_b, _ = await self._montar()
        if cruzado == "A en el lado B":
            lado_a, lado_b = team_a[:2], [team_b[0], team_a[2]]
        else:
            lado_a, lado_b = [team_a[0], team_b[2]], team_b[:2]

        use_case._build_handicap_data = AsyncMock(wraps=use_case._build_handicap_data)

        with pytest.raises(PairingPlayerNotInTeamError):
            await use_case.execute(self._pedir(ronda, lado_a, lado_b), creator_id)
        await self._nada_generado(uow, ronda)
        # Antes de leer hándicaps: ni la RFEG con la competición bloqueada
        use_case._build_handicap_data.assert_not_awaited()

    async def test_a_paired_player_not_enrolled_is_refused_but_not_recorded(self):
        """
        Given una Ryder con equipos 3 contra 3 y alguien sin inscripción (ni equipo)
        When el organizador lo empareja a mano
        Then el bloqueo de inscripción (NOT_ENOUGH_PLAYERS, con él y ENROLLMENT) antes
            que el de los lados, sin generar nada y sin apuntarlo en la sesión (J1)
        """
        uow, use_case, creator_id, ronda, team_a, team_b, _ = await self._montar()
        sin_inscripcion = UserId(uuid4())

        with pytest.raises(PairedPlayersNotEnrolledError) as error:
            await use_case.execute(
                self._pedir(ronda, [team_a[0], sin_inscripcion], team_b[:2]), creator_id
            )

        assert isinstance(error.value, InsufficientPlayersError)
        motivo = motivo_apuntado(error.value)
        assert motivo.reason == NOT_ENOUGH_PLAYERS
        assert [(p.user_id, p.missing) for p in motivo.players] == [
            (sin_inscripcion, MISSING_ENROLLMENT)
        ]
        assert motivo.at is not None
        await self._nada_generado(uow, ronda)
        # Explícito: no se apunta en la sesión (revisión, 22 nov 2026)
        assert (await uow.rounds.find_by_id(ronda.id)).match_generation_block is None

    async def test_a_paired_player_not_enrolled_keeps_an_earlier_block(self):
        """
        Given una sesión con un bloqueo apuntado de antes (sin equipos)
        When el organizador empareja a mano a alguien sin inscripción
        Then la sesión sigue con el bloqueo de antes: este no lo pisa (J1)
        """
        uow, use_case, creator_id, ronda, team_a, team_b, _ = await self._montar()
        async with uow:
            sesion = await uow.rounds.find_by_id(ronda.id)
            sesion.block_match_generation(MatchGenerationBlock(reason=NO_TEAMS))
            await uow.rounds.update(sesion)

        with pytest.raises(PairedPlayersNotEnrolledError):
            await use_case.execute(
                self._pedir(ronda, [team_a[0], UserId(uuid4())], team_b[:2]), creator_id
            )

        assert (await uow.rounds.find_by_id(ronda.id)).match_generation_block.reason == NO_TEAMS

    async def test_everyone_on_their_side_generates_as_today(self):
        """
        Given una Ryder con equipos 3 contra 3
        When el organizador empareja a dos de cada uno en el lado de su equipo
        Then se genera el fourball con ellos
        """
        uow, use_case, creator_id, ronda, team_a, team_b, _ = await self._montar()

        respuesta = await use_case.execute(self._pedir(ronda, team_a[:2], team_b[:2]), creator_id)

        assert respuesta.matches_generated == 1
        [partido] = await uow.matches.find_by_round(ronda.id)
        assert [p.user_id for p in partido.team_a_players] == team_a[:2]
        assert [p.user_id for p in partido.team_b_players] == team_b[:2]
