"""
Tests de integración de `find_by_user_ids_and_competition` (BE #254).

Esta consulta liga la preferencia de nombre de cada jugador con la
clasificación en producción, y ata en corto el `.in_()` de SQLAlchemy contra
el `UserIdDecorator` del módulo: en memoria ese enlace no se ejercita —el
repositorio en memoria compara objetos Python directamente—, así que solo
aquí, contra PostgreSQL, se comprueba que la conversión funciona de verdad.
"""

from datetime import date, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_name import CompetitionName
from src.modules.competition.domain.value_objects.date_range import DateRange
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.location import Location
from src.modules.competition.infrastructure.persistence.sqlalchemy.competition_repository import (
    SQLAlchemyCompetitionRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.enrollment_repository import (
    SQLAlchemyEnrollmentRepository,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.play_mode import PlayMode

pytestmark = [pytest.mark.integration]

BASE_DATE = date(2026, 6, 1)


async def _insert_user(db_session, user_id: UserId) -> None:
    """Fila mínima de usuario: las claves ajenas de enrollments la exigen."""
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
            "email": f"enrollment-by-ids-{user_id.value}@example.com",
            "pw": "$2b$04$placeholder",
            "ca": now,
            "ua": now,
            "ev": False,
            "fla": 0,
            "ia": False,
        },
    )


@pytest_asyncio.fixture
async def creator_id(db_session) -> UserId:
    user_id = UserId.generate()
    await _insert_user(db_session, user_id)
    return user_id


async def _competicion(db_session, creator_id: UserId) -> CompetitionId:
    competition = Competition.create(
        id=CompetitionId(uuid4()),
        creator_id=creator_id,
        name=CompetitionName(f"Name Preference Cup {uuid4().hex[:6]}"),
        dates=DateRange(start_date=BASE_DATE, end_date=BASE_DATE + timedelta(days=5)),
        location=Location(main_country=CountryCode("ES")),
        play_mode=PlayMode.SCRATCH,
        team_1_name="Team A",
        team_2_name="Team B",
    )
    await SQLAlchemyCompetitionRepository(db_session).add(competition)
    await db_session.commit()
    return competition.id


@pytest_asyncio.fixture
async def competition_id(db_session, creator_id) -> CompetitionId:
    return await _competicion(db_session, creator_id)


async def _enroll(db_session, competition_id: CompetitionId, user_id: UserId, use_real_name: bool):
    enrollment = Enrollment.direct_enroll(
        id=EnrollmentId.generate(), competition_id=competition_id, user_id=user_id
    )
    enrollment.set_name_preference(use_real_name)
    repo = SQLAlchemyEnrollmentRepository(db_session)
    await repo.add(enrollment)
    await db_session.commit()
    return enrollment


class TestFindByUserIdsAndCompetition:
    async def test_returns_only_the_enrollments_of_the_requested_users(
        self, db_session, competition_id
    ):
        """
        Dos jugadores inscritos, uno con nombre real y otro con alias; un
        tercero ajeno a la lista de `user_ids` pedida. Solo vuelven los dos
        primeros, cada uno con su preferencia intacta.
        """
        wanted_a = UserId.generate()
        await _insert_user(db_session, wanted_a)
        wanted_b = UserId.generate()
        await _insert_user(db_session, wanted_b)
        not_wanted = UserId.generate()
        await _insert_user(db_session, not_wanted)

        await _enroll(db_session, competition_id, wanted_a, use_real_name=True)
        await _enroll(db_session, competition_id, wanted_b, use_real_name=False)
        await _enroll(db_session, competition_id, not_wanted, use_real_name=True)

        repo = SQLAlchemyEnrollmentRepository(db_session)
        found = await repo.find_by_user_ids_and_competition([wanted_a, wanted_b], competition_id)

        by_user = {e.user_id: e for e in found}
        assert set(by_user) == {wanted_a, wanted_b}
        assert by_user[wanted_a].use_real_name is True
        assert by_user[wanted_b].use_real_name is False

    async def test_returns_empty_list_for_an_empty_user_id_list(self, db_session, competition_id):
        """Sin `user_ids` no hay nada que pedir: ni una consulta de más."""
        repo = SQLAlchemyEnrollmentRepository(db_session)

        found = await repo.find_by_user_ids_and_competition([], competition_id)

        assert found == []

    async def test_ignores_enrollments_of_the_same_users_in_another_competition(
        self, db_session, competition_id, creator_id
    ):
        """
        La búsqueda va acotada por competición además de por usuario: la
        misma persona inscrita en dos torneos no arrastra la preferencia del
        otro.
        """
        other_competition = Competition.create(
            id=CompetitionId(uuid4()),
            creator_id=creator_id,
            name=CompetitionName(f"Other Cup {uuid4().hex[:6]}"),
            dates=DateRange(start_date=BASE_DATE, end_date=BASE_DATE + timedelta(days=5)),
            location=Location(main_country=CountryCode("ES")),
            play_mode=PlayMode.SCRATCH,
            team_1_name="Team A",
            team_2_name="Team B",
        )
        await SQLAlchemyCompetitionRepository(db_session).add(other_competition)
        await db_session.commit()

        player = UserId.generate()
        await _insert_user(db_session, player)
        await _enroll(db_session, other_competition.id, player, use_real_name=True)

        repo = SQLAlchemyEnrollmentRepository(db_session)
        found = await repo.find_by_user_ids_and_competition([player], competition_id)

        assert found == []


class TestNoHiddenLimit:
    """BE #314: en Postgres las consultas por competición no recortan a 100 a escondidas."""

    async def test_find_by_competition_and_its_status_variant_return_more_than_one_hundred(
        self, db_session, competition_id
    ):
        """
        Given 120 inscripciones aprobadas
        When se piden por competición, con y sin estado
        Then llegan las 120. Con el LIMIT 100 por defecto, seis casos de uso (equipos,
        partidos, listado, cierre, logros) dejaban fuera a los inscritos a partir del 101
        """
        for _ in range(120):
            user_id = UserId.generate()
            await _insert_user(db_session, user_id)
            await _enroll(db_session, competition_id, user_id, use_real_name=True)

        repo = SQLAlchemyEnrollmentRepository(db_session)

        assert len(await repo.find_by_competition(competition_id)) == 120
        assert (
            len(
                await repo.find_by_competition_and_status(competition_id, EnrollmentStatus.APPROVED)
            )
            == 120
        )
        assert len(await repo.find_by_competition(competition_id, limit=50, offset=100)) == 20

    async def test_find_by_user_returns_more_than_one_hundred(self, db_session, creator_id):
        """
        Given un jugador con 120 inscripciones, una por competición
        When se piden las suyas
        Then llegan las 120. Con el LIMIT 100 por defecto, la lista de
        competiciones, la ficha y sus estadísticas perdían las de más
        """
        jugador = UserId.generate()
        await _insert_user(db_session, jugador)
        for _ in range(120):
            await _enroll(db_session, await _competicion(db_session, creator_id), jugador, True)

        repo = SQLAlchemyEnrollmentRepository(db_session)

        assert len(await repo.find_by_user(jugador)) == 120
        assert len(await repo.find_by_user(jugador, limit=50, offset=100)) == 20


class TestFindCompetitionsWithOpenEnrollment:
    """
    `find_open_enrollments_in_unfinished_competitions` (1 y 2 dic 2026, ADR-059): las
    competiciones sin terminar ni cancelar en las que el jugador tiene una inscripción no
    final (aprobada, pedida o invitada), con su estado. Mientras haya alguna, su cuenta no
    se puede borrar.
    """

    @pytest.mark.parametrize(
        ("estado_de_la_competicion", "cuenta"),
        [
            ("DRAFT", True),
            ("ACTIVE", True),
            ("CLOSED", True),
            ("IN_PROGRESS", True),
            ("COMPLETED", False),
            ("CANCELLED", False),
        ],
    )
    async def test_find_open_by_competition_status_counts_only_unfinished(
        self, db_session, competition_id, estado_de_la_competicion, cuenta
    ):
        """
        Given: una inscripción aprobada en una competición en cada estado
        When: se pregunta por su jugador
        Then: cuenta en las vivas; no en las terminadas ni canceladas
        """
        jugador = UserId.generate()
        await _insert_user(db_session, jugador)
        await _enroll(db_session, competition_id, jugador, use_real_name=True)
        await db_session.execute(
            text("UPDATE competitions SET status = :s WHERE id = :id"),
            {"s": estado_de_la_competicion, "id": str(competition_id.value)},
        )
        await db_session.commit()

        repo = SQLAlchemyEnrollmentRepository(db_session)

        esperado = [(competition_id, EnrollmentStatus.APPROVED)] if cuenta else []
        assert await repo.find_open_enrollments_in_unfinished_competitions(jugador) == esperado

    @pytest.mark.parametrize(
        ("estado", "cuenta"),
        [
            ("REQUESTED", True),
            ("INVITED", True),
            ("APPROVED", True),
            ("WITHDRAWN", False),
            ("REJECTED", False),
            ("CANCELLED", False),
        ],
    )
    async def test_find_open_by_enrollment_status_counts_only_non_final(
        self, db_session, competition_id, estado, cuenta
    ):
        """
        Given: una inscripción en cada estado, en una competición viva
        When: se pregunta por su jugador
        Then: la competición sale con una pedida, invitada o aprobada; no con una final
        """
        jugador = UserId.generate()
        await _insert_user(db_session, jugador)
        enrollment = await _enroll(db_session, competition_id, jugador, use_real_name=True)
        await db_session.execute(
            text("UPDATE enrollments SET status = :s WHERE id = :id"),
            {"s": estado, "id": str(enrollment.id.value)},
        )
        await db_session.commit()

        repo = SQLAlchemyEnrollmentRepository(db_session)

        esperado = [(competition_id, EnrollmentStatus(estado))] if cuenta else []
        assert await repo.find_open_enrollments_in_unfinished_competitions(jugador) == esperado
