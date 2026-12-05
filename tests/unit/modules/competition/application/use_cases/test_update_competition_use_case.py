"""Tests para UpdateCompetitionUseCase."""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.competition_dto import (
    CreateCompetitionRequestDTO,
    UpdateCompetitionRequestDTO,
)
from src.modules.competition.application.use_cases.create_competition_use_case import (
    CreateCompetitionUseCase,
)
from src.modules.competition.application.use_cases.update_competition_use_case import (
    CompetitionNotEditableError,
    CompetitionNotFoundError,
    NotCompetitionCreatorError,
    UpdateCompetitionUseCase,
)
from src.modules.competition.domain.entities.competition import GolfCoursesOutsideLocationError
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.services.location_builder import LocationBuilder
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_name import CompetitionName
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.competition.domain.value_objects.round_status import RoundStatus
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.country_code import CountryCode
from src.shared.domain.value_objects.match_format import MatchFormat
from tests.unit.modules.competition.application.use_cases.helpers import USUARIOS_CON_GENERO


def _campos(**pais_por_id):
    """Repositorio de campos de mentira: solo sabe el país de cada uno."""

    class _Campos:
        async def find_by_id(self, golf_course_id):
            pais = pais_por_id.get(str(golf_course_id.value))
            return SimpleNamespace(country_code=CountryCode(pais)) if pais else None

    return _Campos()


# Marcar todos los tests de este fichero para que se ejecuten con asyncio
pytestmark = pytest.mark.asyncio


class TestUpdateCompetitionUseCase:
    """Suite de tests para el caso de uso UpdateCompetitionUseCase."""

    @pytest.fixture
    def uow(self) -> InMemoryUnitOfWork:
        """Fixture que proporciona una Unit of Work en memoria para cada test."""
        return InMemoryUnitOfWork()

    @pytest.fixture
    def creator_id(self) -> UserId:
        """Fixture que proporciona un ID de usuario creador."""
        return UserId(uuid4())

    async def test_should_update_competition_name_successfully(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Verifica que se puede actualizar el nombre de una competición.

        Given: Una competición existente en estado DRAFT
        When: Se actualiza solo el nombre
        Then: El nombre se actualiza correctamente
        """
        # Arrange: Crear competición
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        create_request = CreateCompetitionRequestDTO(
            name="Original Name",
            start_date=date(2025, 6, 1),
            end_date=date(2025, 6, 3),
            main_country="ES",
            play_mode="SCRATCH",
        )
        created = await create_use_case.execute(create_request, creator_id)

        # Act: Actualizar nombre
        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        update_request = UpdateCompetitionRequestDTO(name="Updated Name")

        response = await update_use_case.execute(
            CompetitionId(created.id), update_request, creator_id
        )

        # Assert
        assert response.name == "Updated Name"
        assert response.id == created.id

        # Verificar en BD
        competition = await uow.competitions.find_by_id(CompetitionId(created.id))
        assert str(competition.name) == "Updated Name"

    async def test_should_update_accompanying_countries_without_resending_main_country(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Verifica que los países acompañantes se pueden cambiar por sí solos.

        Given: Una competición en España, sin acompañantes
        When: Se manda solo `countries`, sin repetir el país principal
        Then: El acompañante queda guardado

        La localización se reconstruía solo si llegaba `main_country`, así que
        una edición de solo los acompañantes devolvía 200 sin cambiar nada.
        """
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        created = await create_use_case.execute(
            CreateCompetitionRequestDTO(
                name="Original",
                start_date=date(2025, 6, 1),
                end_date=date(2025, 6, 3),
                main_country="ES",
                play_mode="SCRATCH",
            ),
            creator_id,
        )

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(countries=["PT"]),
            creator_id,
        )

        competition = await uow.competitions.find_by_id(CompetitionId(created.id))
        assert str(competition.location.main_country) == "ES"
        assert str(competition.location.adjacent_country_1) == "PT"

    async def test_should_update_adjacent_country_without_resending_main_country(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """Lo mismo con el nombre canónico del campo, no solo con `countries`."""
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        created = await create_use_case.execute(
            CreateCompetitionRequestDTO(
                name="Original",
                start_date=date(2025, 6, 1),
                end_date=date(2025, 6, 3),
                main_country="ES",
                play_mode="SCRATCH",
            ),
            creator_id,
        )

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(adjacent_country_1="FR"),
            creator_id,
        )

        competition = await uow.competitions.find_by_id(CompetitionId(created.id))
        assert str(competition.location.main_country) == "ES"
        assert str(competition.location.adjacent_country_1) == "FR"

    async def test_should_remove_accompanying_countries_with_an_empty_list(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Verifica que una lista vacía quita los acompañantes.

        Es como los quita la pantalla: manda `countries: []`, no omite el campo.
        """
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        created = await create_use_case.execute(
            CreateCompetitionRequestDTO(
                name="Original",
                start_date=date(2025, 6, 1),
                end_date=date(2025, 6, 3),
                main_country="ES",
                play_mode="SCRATCH",
                countries=["PT"],
            ),
            creator_id,
        )

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(countries=[]),
            creator_id,
        )

        competition = await uow.competitions.find_by_id(CompetitionId(created.id))
        assert str(competition.location.main_country) == "ES"
        assert competition.location.adjacent_country_1 is None

    async def test_should_leave_location_untouched_when_no_country_is_sent(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """Lo que no se manda no se toca: una edición de solo el nombre no borra países."""
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        created = await create_use_case.execute(
            CreateCompetitionRequestDTO(
                name="Original",
                start_date=date(2025, 6, 1),
                end_date=date(2025, 6, 3),
                main_country="ES",
                play_mode="SCRATCH",
                countries=["PT"],
            ),
            creator_id,
        )

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(name="Updated"),
            creator_id,
        )

        competition = await uow.competitions.find_by_id(CompetitionId(created.id))
        assert str(competition.location.main_country) == "ES"
        assert str(competition.location.adjacent_country_1) == "PT"

    async def _competicion(self, uow, creator_id, countries=None):
        """Competición en DRAFT, en España, con los acompañantes que se pidan."""
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        return await create_use_case.execute(
            CreateCompetitionRequestDTO(
                name="Original",
                start_date=date(2025, 6, 1),
                end_date=date(2025, 6, 3),
                main_country="ES",
                play_mode="SCRATCH",
                countries=countries,
            ),
            creator_id,
        )

    async def _localizacion(self, uow, competition_id):
        competition = await uow.competitions.find_by_id(CompetitionId(competition_id))
        return [str(c) for c in competition.location.get_all_countries()]

    async def test_should_keep_the_other_accompanying_country_when_only_one_is_sent(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Given: Una competición en ES con PT y FR
        When: Se manda solo `adjacent_country_1`, repitiendo PT
        Then: FR sigue ahí

        La localización se reconstruye entera con lo que llegue, así que un campo
        suelto borraba los demás sin decir nada.
        """
        created = await self._competicion(uow, creator_id, countries=["PT", "FR"])

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(adjacent_country_1="PT"),
            creator_id,
        )

        assert await self._localizacion(uow, created.id) == ["ES", "PT", "FR"]

    async def test_should_not_move_the_second_slot_into_the_first(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Given: Una competición en ES con PT
        When: Se manda solo `adjacent_country_2`
        Then: PT se queda donde estaba y el nuevo va al segundo hueco

        El constructor coloca los códigos en el orden en que los recibe, así que un
        segundo país suelto se convertía en el primero y borraba al que había.
        """
        created = await self._competicion(uow, creator_id, countries=["PT"])

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(adjacent_country_2="FR"),
            creator_id,
        )

        assert await self._localizacion(uow, created.id) == ["ES", "PT", "FR"]

    async def test_the_countries_list_replaces_all_the_accompanying_countries(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """Cuando llega la lista, manda entera: lo que no está en ella se va."""
        created = await self._competicion(uow, creator_id, countries=["PT", "FR"])

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(countries=["PT"]),
            creator_id,
        )

        assert await self._localizacion(uow, created.id) == ["ES", "PT"]

    async def test_an_explicit_null_leaves_the_countries_alone(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Given: Una competición en ES con PT y FR
        When: Llega `countries: null`, como hace un cliente que serializa el
              formulario entero con sus huecos
        Then: No se toca nada

        `null` no es «quítalos»: eso es la lista vacía. Mirar solo qué campos trae
        el payload no distinguía los dos casos y borraba los países.
        """
        created = await self._competicion(uow, creator_id, countries=["PT", "FR"])

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(countries=None),
            creator_id,
        )

        assert await self._localizacion(uow, created.id) == ["ES", "PT", "FR"]

    async def test_changing_the_main_country_drops_the_accompanying_ones(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """Cambiar de país principal rehace la localización: es lo que ya hacía.

        Conservar los acompañantes sería peor: dejarían de ser adyacentes al nuevo
        principal y la edición fallaría con un 400.
        """
        created = await self._competicion(uow, creator_id, countries=["PT"])

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(main_country="FR"),
            creator_id,
        )

        assert await self._localizacion(uow, created.id) == ["FR"]

    async def test_should_update_multiple_fields(self, uow: InMemoryUnitOfWork, creator_id: UserId):
        """
        Verifica que se pueden actualizar múltiples campos a la vez.

        Given: Una competición existente
        When: Se actualizan nombre, fechas y país
        Then: Todos los campos se actualizan correctamente
        """
        # Arrange
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        create_request = CreateCompetitionRequestDTO(
            name="Original",
            start_date=date(2025, 6, 1),
            end_date=date(2025, 6, 3),
            main_country="ES",
            play_mode="SCRATCH",
        )
        created = await create_use_case.execute(create_request, creator_id)

        # Act
        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        update_request = UpdateCompetitionRequestDTO(
            name="Updated",
            start_date=date(2025, 7, 1),
            end_date=date(2025, 7, 3),
            main_country="FR",
        )

        await update_use_case.execute(CompetitionId(created.id), update_request, creator_id)

        # Assert
        competition = await uow.competitions.find_by_id(CompetitionId(created.id))
        assert str(competition.name) == "Updated"
        assert competition.dates.start_date == date(2025, 7, 1)
        assert competition.dates.end_date == date(2025, 7, 3)
        assert competition.location.main_country.value == "FR"

    async def test_should_update_play_mode_from_scratch_to_handicap(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Verifica que se puede cambiar el play_mode de SCRATCH a HANDICAP.

        Given: Competición con play_mode SCRATCH
        When: Se actualiza a HANDICAP
        Then: El play_mode se actualiza correctamente
        """
        # Arrange
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        create_request = CreateCompetitionRequestDTO(
            name="Test",
            start_date=date(2025, 6, 1),
            end_date=date(2025, 6, 3),
            main_country="ES",
            play_mode="SCRATCH",
        )
        created = await create_use_case.execute(create_request, creator_id)

        # Act
        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        update_request = UpdateCompetitionRequestDTO(play_mode="HANDICAP")

        await update_use_case.execute(CompetitionId(created.id), update_request, creator_id)

        # Assert
        competition = await uow.competitions.find_by_id(CompetitionId(created.id))
        assert competition.play_mode.value == "HANDICAP"

    async def test_should_raise_error_when_competition_not_found(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Verifica que se lanza excepción si la competición no existe.

        Given: Un ID de competición inexistente
        When: Se intenta actualizar
        Then: Se lanza CompetitionNotFoundError
        """
        # Arrange
        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        fake_id = CompetitionId(uuid4())
        update_request = UpdateCompetitionRequestDTO(name="Test")

        # Act & Assert
        with pytest.raises(CompetitionNotFoundError) as exc_info:
            await update_use_case.execute(fake_id, update_request, creator_id)

        assert "No existe competición" in str(exc_info.value)

    async def test_should_raise_error_when_not_creator(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Verifica que solo el creador puede actualizar.

        Given: Una competición creada por user A
        When: User B intenta actualizar
        Then: Se lanza NotCompetitionCreatorError
        """
        # Arrange: Crear con creator_id
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        create_request = CreateCompetitionRequestDTO(
            name="Test",
            start_date=date(2025, 6, 1),
            end_date=date(2025, 6, 3),
            main_country="ES",
            play_mode="SCRATCH",
        )
        created = await create_use_case.execute(create_request, creator_id)

        # Act & Assert: Intentar actualizar con otro usuario
        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        other_user = UserId(uuid4())
        update_request = UpdateCompetitionRequestDTO(name="Hacked")

        with pytest.raises(NotCompetitionCreatorError) as exc_info:
            await update_use_case.execute(CompetitionId(created.id), update_request, other_user)

        assert "Solo el creador" in str(exc_info.value)

    async def _create_and_open(self, uow, creator_id, **extra):
        """Crea una competicion y la deja con las inscripciones abiertas."""
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        create_request = CreateCompetitionRequestDTO(
            name="Test",
            start_date=date(2025, 6, 1),
            end_date=date(2025, 6, 3),
            main_country="ES",
            play_mode="SCRATCH",
            **extra,
        )
        created = await create_use_case.execute(create_request, creator_id)

        return created

    async def _create_scheduled(self, uow, creator_id, dias):
        """Crea una competicion que todavia espera su apertura programada."""
        return await self._create_and_open(uow, creator_id, enrollment_opens_days_before=dias)

    async def _approved_count(self, uow, competition_id):
        """Cuantos hay dentro. Ojo: el creador se auto-inscribe al crear."""
        async with uow:
            return await uow.enrollments.count_approved(CompetitionId(competition_id))

    async def _cap_of(self, uow, competition_id):
        async with uow:
            competition = await uow.competitions.find_by_id(CompetitionId(competition_id))
            return competition.max_players

    async def _approve_enrollments(self, uow, competition_id, cuantas):
        """Mete `cuantas` inscripciones aceptadas en la competicion."""
        async with uow:
            for _ in range(cuantas):
                await uow.enrollments.save(
                    Enrollment(
                        id=EnrollmentId.generate(),
                        competition_id=CompetitionId(competition_id),
                        user_id=UserId(str(uuid4())),
                        status=EnrollmentStatus.APPROVED,
                    )
                )
            await uow.commit()

    async def test_can_still_be_fixed_while_enrollment_is_open(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """BE #323: con las inscripciones abiertas todavia se corrige el montaje.

        Given: Una competicion con las inscripciones abiertas (ACTIVE)
        When: Se actualiza
        Then: Se aplica el cambio
        """
        created = await self._create_and_open(uow, creator_id)

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        result = await update_use_case.execute(
            CompetitionId(created.id), UpdateCompetitionRequestDTO(name="Ya con nombre"), creator_id
        )

        assert result.name == "Ya con nombre"

    async def test_should_raise_error_once_enrollment_is_closed(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """
        Verifica que al cerrar inscripciones deja de poder editarse.

        Given: Una competicion con las inscripciones cerradas (CLOSED)
        When: Se intenta actualizar
        Then: Se lanza CompetitionNotEditableError
        """
        created = await self._create_and_open(uow, creator_id)
        async with uow:
            competition = await uow.competitions.find_by_id(CompetitionId(created.id))
            competition.close_enrollments()
            await uow.competitions.update(competition)
            await uow.commit()

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        update_request = UpdateCompetitionRequestDTO(name="Cannot Update")

        with pytest.raises(CompetitionNotEditableError):
            await update_use_case.execute(CompetitionId(created.id), update_request, creator_id)

    async def _schedule_a_round(self, uow, competition_id):
        """Deja una ronda programada: a partir de ahi hay calendario."""
        async with uow:
            await uow.rounds.add(
                Round(
                    id=RoundId.generate(),
                    competition_id=CompetitionId(competition_id),
                    golf_course_id=GolfCourseId.generate(),
                    round_date=date(2025, 6, 1),
                    session_type=SessionType.MORNING,
                    match_format=MatchFormat.FOURBALL,
                    status=RoundStatus.SCHEDULED,
                    handicap_mode=None,
                    allowance_percentage=None,
                    created_at=ahora_utc_sin_zona(),
                    updated_at=ahora_utc_sin_zona(),
                )
            )
            await uow.commit()

    async def test_cannot_be_edited_once_there_is_a_schedule(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """Con calendario ya montado, la configuracion no se toca.

        Given: Una competicion con inscripciones abiertas y una ronda programada
        When: Se intentan mover las fechas
        Then: Se rechaza

        `ACTIVE` no significa «todavia no hay nada montado»: se vuelve a ACTIVE
        desde CLOSED con `reopen_enrollments`, y entonces ya puede haber rondas,
        equipos y partidos. Mover las fechas dejaria esas rondas fuera del rango
        del torneo, un estado que la propia aplicacion considera invalido.
        """
        created = await self._create_and_open(uow, creator_id)
        await self._schedule_a_round(uow, created.id)

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )

        with pytest.raises(CompetitionNotEditableError):
            await update_use_case.execute(
                CompetitionId(created.id),
                UpdateCompetitionRequestDTO(start_date=date(2025, 8, 1), end_date=date(2025, 8, 3)),
                creator_id,
            )

    async def test_without_a_schedule_it_can_still_be_edited(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """Sin calendario, que es el caso que motivo todo esto, se sigue pudiendo."""
        created = await self._create_and_open(uow, creator_id)

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(start_date=date(2025, 8, 1), end_date=date(2025, 8, 3)),
            creator_id,
        )

        assert await self._cap_of(uow, created.id) is not None

    async def test_the_scheduled_opening_can_be_called_off(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """Quitar la fecha de apertura tiene que poder hacerse.

        Given: Una competicion con la apertura programada
        When: Se manda `enrollment_opens_days_before: null`
        Then: Se queda sin fecha, y ya no se abrira sola

        Es el mismo agujero que BE #313 cerro para el cupo y los paises: si
        `null` se lee como «no lo toques», el organizador que se arrepiente
        sigue teniendo el torneo programado.
        """
        # Ya nace programada: programar sobre una abierta es un error desde
        # BE #332, porque no significa nada
        dias = 5
        created = await self._create_scheduled(uow, creator_id, dias)
        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )

        await update_use_case.execute(
            CompetitionId(created.id),
            UpdateCompetitionRequestDTO(enrollment_opens_days_before=None),
            creator_id,
        )

        async with uow:
            competition = await uow.competitions.find_by_id(CompetitionId(created.id))
            assert competition.enrollment_opens_days_before is None

    async def test_not_sending_the_opening_leaves_it_alone(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """Y no mandarla no la borra: son dos cosas distintas."""
        # Ya nace programada: programar sobre una abierta es un error desde
        # BE #332, porque no significa nada
        dias = 5
        created = await self._create_scheduled(uow, creator_id, dias)
        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )

        await update_use_case.execute(
            CompetitionId(created.id), UpdateCompetitionRequestDTO(name="Otro nombre"), creator_id
        )

        async with uow:
            competition = await uow.competitions.find_by_id(CompetitionId(created.id))
            assert competition.enrollment_opens_days_before == dias

    async def test_the_cap_cannot_drop_below_the_people_already_in(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """El cupo no puede quedarse por debajo de quien ya esta dentro.

        Given: Una competicion con 6 inscripciones aceptadas
        When: Se intenta bajar el cupo a 4
        Then: Se rechaza, porque dejaria a dos personas fuera de un torneo al
              que ya estaban apuntadas
        """
        created = await self._create_and_open(uow, creator_id, max_players=12)
        await self._approve_enrollments(uow, created.id, 6)

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )

        with pytest.raises(CompetitionNotEditableError):
            await update_use_case.execute(
                CompetitionId(created.id), UpdateCompetitionRequestDTO(max_players=4), creator_id
            )

    async def test_the_cap_can_drop_to_exactly_the_people_already_in(
        self, uow: InMemoryUnitOfWork, creator_id: UserId
    ):
        """Justo hasta los que hay si se puede: nadie se queda fuera."""
        created = await self._create_and_open(uow, creator_id, max_players=12)
        await self._approve_enrollments(uow, created.id, 5)
        # El creador ya cuenta como inscrito desde que crea la competicion
        dentro = await self._approved_count(uow, created.id)

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id), UpdateCompetitionRequestDTO(max_players=dentro), creator_id
        )

        assert await self._cap_of(uow, created.id) == dentro

    async def test_the_cap_can_always_grow(self, uow: InMemoryUnitOfWork, creator_id: UserId):
        """Subirlo no deja a nadie fuera, asi que no hay nada que comprobar."""
        created = await self._create_and_open(uow, creator_id, max_players=12)
        await self._approve_enrollments(uow, created.id, 6)

        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        await update_use_case.execute(
            CompetitionId(created.id), UpdateCompetitionRequestDTO(max_players=24), creator_id
        )

        assert await self._cap_of(uow, created.id) == 24

    async def test_should_commit_transaction(self, uow: InMemoryUnitOfWork, creator_id: UserId):
        """
        Verifica que la transacción se hace commit correctamente.

        Given: Una actualización válida
        When: Se ejecuta el caso de uso
        Then: Se llama a commit() en el UoW
        """
        # Arrange
        create_use_case = CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        )
        create_request = CreateCompetitionRequestDTO(
            name="Test",
            start_date=date(2025, 6, 1),
            end_date=date(2025, 6, 3),
            main_country="ES",
            play_mode="SCRATCH",
        )
        created = await create_use_case.execute(create_request, creator_id)

        # Act
        update_use_case = UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        )
        update_request = UpdateCompetitionRequestDTO(name="Updated")

        await update_use_case.execute(CompetitionId(created.id), update_request, creator_id)

        # Assert
        assert uow.committed is True


class TestLaUbicacionNoDejaCamposFuera:
    """
    Los campos siguen en los países de la competición al editarla (3 oct 2026).

    El país de un campo solo se miraba al añadirlo: pasar la competición a otro
    país la dejaba con campos de un país que ya no es el suyo.
    """

    @pytest.fixture
    def uow(self) -> InMemoryUnitOfWork:
        return InMemoryUnitOfWork()

    @pytest.fixture
    def creator_id(self) -> UserId:
        return UserId(uuid4())

    async def _con_un_campo_de_espana(self, uow, creator_id):
        creada = await CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        ).execute(
            CreateCompetitionRequestDTO(
                name="Original",
                start_date=date(2030, 6, 1),
                end_date=date(2030, 6, 3),
                main_country="ES",
                play_mode="SCRATCH",
            ),
            creator_id,
        )
        campo = GolfCourseId(uuid4())
        async with uow:
            competicion = await uow.competitions.find_by_id(CompetitionId(creada.id))
            competicion.add_golf_course(campo, CountryCode("ES"))
            await uow.competitions.update(competicion)
        return CompetitionId(creada.id), _campos(**{str(campo.value): "ES"})

    async def test_u_l1_pasarla_a_otro_pais_con_un_campo_del_anterior_falla(self, uow, creator_id):
        competicion, campos = await self._con_un_campo_de_espana(uow, creator_id)

        with pytest.raises(GolfCoursesOutsideLocationError, match="ES"):
            await UpdateCompetitionUseCase(
                uow, LocationBuilder(uow.countries), campos, usuarios=USUARIOS_CON_GENERO
            ).execute(competicion, UpdateCompetitionRequestDTO(main_country="FR"), creator_id)

    async def test_u_l2_con_el_anterior_como_adyacente_se_guarda(self, uow, creator_id):
        competicion, campos = await self._con_un_campo_de_espana(uow, creator_id)

        await UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), campos, usuarios=USUARIOS_CON_GENERO
        ).execute(
            competicion,
            UpdateCompetitionRequestDTO(main_country="FR", countries=["ES"]),
            creator_id,
        )

        guardada = await uow.competitions.find_by_id(competicion)
        assert str(guardada.location.main_country) == "FR"


class TestRenombrar:
    """#540: el nombre se guarda tal cual, pero no se repite sin distinguir mayúsculas."""

    async def _crear(self, uow, creador, nombre):
        return await CreateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), USUARIOS_CON_GENERO
        ).execute(
            CreateCompetitionRequestDTO(
                name=nombre,
                start_date=date(2030, 6, 1),
                end_date=date(2030, 6, 3),
                main_country="ES",
                play_mode="SCRATCH",
            ),
            creador,
        )

    async def _renombrar(self, uow, competicion, creador, nombre):
        return await UpdateCompetitionUseCase(
            uow, LocationBuilder(uow.countries), _campos(), usuarios=USUARIOS_CON_GENERO
        ).execute(CompetitionId(competicion.id), UpdateCompetitionRequestDTO(name=nombre), creador)

    async def test_a_otro_nombre_que_ya_tiene_es_repetido(self):
        from src.modules.competition.application.exceptions import (
            CompetitionAlreadyExistsError,
        )

        uow, creador = InMemoryUnitOfWork(), UserId(uuid4())
        await self._crear(uow, creador, "Copa X")
        otra = await self._crear(uow, creador, "Otra copa")

        with pytest.raises(CompetitionAlreadyExistsError):
            await self._renombrar(uow, otra, creador, "copa  x")

    async def test_cambiar_solo_las_mayusculas_de_la_suya_se_puede(self):
        uow, creador = InMemoryUnitOfWork(), UserId(uuid4())
        copa = await self._crear(uow, creador, "Copa x")

        renombrada = await self._renombrar(uow, copa, creador, "COPA X")

        assert renombrada.name == "COPA X"

    async def test_un_nombre_antiguo_que_no_cambia_no_se_revalida(self):
        """Uno guardado con las reglas de antes no impide editar otros campos (revisor)."""
        uow, creador = InMemoryUnitOfWork(), UserId(uuid4())
        copa = await self._crear(uow, creador, "Copa x")
        async with uow:
            guardada = await uow.competitions.find_by_id(CompetitionId(copa.id))
            guardada._name = CompetitionName.guardado("<B>X</B>")
            await uow.competitions.update(guardada)

        editada = await self._renombrar(uow, copa, creador, "<B>X</B>")
        # Reenviado con espacios de más sigue siendo el mismo (CodeRabbit)
        con_espacios = await self._renombrar(uow, copa, creador, " <B>X</B>  ")

        assert editada.name == "<B>X</B>"
        assert con_espacios.name == "<B>X</B>"
