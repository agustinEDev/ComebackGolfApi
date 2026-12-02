"""
Caso de Uso: Crear Competition.

Permite a un usuario crear una nueva competición en estado DRAFT.
"""

from typing import Any

from src.modules.competition.application.dto.competition_dto import (
    CreateCompetitionRequestDTO,
    CreateCompetitionResponseDTO,
)
from src.modules.competition.application.exceptions import CompetitionAlreadyExistsError
from src.modules.competition.application.mappers.competition_mapper import CompetitionDTOMapper
from src.modules.competition.application.services.genero_obligatorio import exigir_genero
from src.modules.competition.application.services.handicap_obligatorio import exigir_handicap
from src.modules.competition.domain.entities.competition import (
    RYDER_SIN_STROKE_PLAY,
    Competition,
    TournamentTypeError,
)
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.competition_policy import CompetitionPolicy
from src.modules.competition.domain.services.location_builder import LocationBuilder
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_name import (
    CompetitionName,
)
from src.modules.competition.domain.value_objects.date_range import DateRange
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.team_assignment import TeamAssignment
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.play_mode import PlayMode


class CreateCompetitionUseCase:
    """
    Caso de uso para crear una nueva competición.

    Orquesta:
    1. Validación de unicidad del nombre
    2. Construcción de Value Objects (usando LocationBuilder para validar países)
    3. Creación de la entidad Competition
    4. Persistencia mediante UoW

    Responsabilidades:
    - Convertir DTOs a Value Objects
    - Validar reglas de negocio de aplicación (nombre único)
    - Delegar validaciones de dominio a Domain Services
    - Crear la entidad de dominio
    - Persistir mediante repositorio
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        location_builder: LocationBuilder,
        user_repository: UserRepositoryInterface,
    ):
        """
        Constructor.

        Args:
            uow: Unit of Work para gestionar transacciones
            location_builder: Domain Service para construir Location (patrón UserFinder)
            user_repository: Para exigir el género del organizador, que juega (#710)
        """
        self._uow = uow
        self._location_builder = location_builder
        self._user_repo = user_repository

    async def execute(
        self, request: CreateCompetitionRequestDTO, creator_id: UserId
    ) -> CreateCompetitionResponseDTO:
        """
        Ejecuta el caso de uso de creación de competición.

        Args:
            request: DTO con los datos de la competición
            creator_id: ID del usuario que crea la competición

        Returns:
            DTO con los datos de la competición creada

        Raises:
            CompetitionAlreadyExistsError: Si ya existe una competición con ese nombre
            InvalidCountryError: Si algún país no existe o no es adyacente (from LocationBuilder)
            ValueError: Si los Value Objects no son válidos
        """
        async with self._uow:
            # 0. Su cuenta, activa y bloqueada hasta guardar: un borrado a la vez espera,
            #    o ya ganó y aquí no se crea nada a su nombre (ADR-059)
            await bloquea_la_cuenta_activa(self._user_repo, creator_id)

            # 1. Business logic guard: Validar límite de competiciones por creador
            existing_count = await self._uow.competitions.count_by_creator(creator_id)
            CompetitionPolicy.can_create_competition(creator_id, existing_count)

            # 2. Business logic guard: Validar rango de fechas razonable
            CompetitionPolicy.validate_date_range(
                request.start_date, request.end_date, request.name
            )

            # 3. Validar que el nombre no exista para este creador
            name_vo = CompetitionName(request.name)
            existing = await self._uow.competitions.exists_with_name(name_vo, creator_id)
            if existing:
                raise CompetitionAlreadyExistsError(
                    f"Ya existe una competición con el nombre '{name_vo}'"
                )

            # 4. Construir Location usando Domain Service (valida países y adyacencias)
            location = await self._location_builder.build_from_codes(
                main_country=request.main_country,
                adjacent_country_1=request.adjacent_country_1,
                adjacent_country_2=request.adjacent_country_2,
            )

            # 5. Construir PlayMode
            play_mode = PlayMode(request.play_mode)

            # 6. Construir DateRange
            date_range = DateRange(start_date=request.start_date, end_date=request.end_date)

            # 7. Construir TeamAssignment desde string (solo llega en una Ryder)
            team_assignment_vo = (
                TeamAssignment(request.team_assignment) if request.team_assignment else None
            )

            # 8. Crear la entidad Competition usando factory method
            competition = Competition.create(
                id=CompetitionId.generate(),
                creator_id=creator_id,
                name=name_vo,
                dates=date_range,
                location=location,
                team_1_name=request.team_1_name,
                team_2_name=request.team_2_name,
                play_mode=play_mode,
                max_players=request.max_players,
                team_assignment=team_assignment_vo,
                max_playing_handicap=request.max_playing_handicap,
                enrollment_opens_days_before=request.enrollment_opens_days_before,
                visibility=request.visibility,
                setup_mode=request.setup_mode,
                tournament_type=request.tournament_type,
                # Solo de un Stableford o un Medal; a una Ryder se le rechaza
                **self._ajustes_de_stroke_play(request),
            )

            # 9. Sin apertura programada, nace con las inscripciones ABIERTAS
            #    (BE #332). Se abre llamando a `activate()` y no naciendo en
            #    ACTIVE desde el factory para que pase por las reglas de abrir,
            #    las mismas que cuando se abre después.
            #
            #    Va en la misma operacion, no en una segunda llamada desde la
            #    app: crear y activar por separado deja la competicion creada y
            #    cerrada si falla la segunda, con el organizador creyendo que
            #    esta abierta.
            if request.enrollment_opens_days_before is None:
                competition.activate()

            # 10. Persistir la competición
            await self._uow.competitions.add(competition)

            # 11. Auto-enroll del creador como jugador APPROVED, salvo que en un
            # stroke play diga que no juega (#552). Juega, así que su género hace
            # falta como el de cualquier inscrito (#710)
            if competition.stroke_play is not None and not request.organizer_plays:
                return self._respuesta(competition)
            await exigir_genero(self._user_repo, creator_id, es_quien_se_apunta=True, al_crear=True)
            # Y en un Stableford o un Medal, su hándicap: de él sale su categoría (#251)
            await exigir_handicap(
                self._user_repo, competition, creator_id, es_quien_se_apunta=True, al_crear=True
            )
            creator_enrollment = Enrollment.direct_enroll(
                id=EnrollmentId.generate(),
                competition_id=competition.id,
                user_id=creator_id,
            )
            await self._uow.enrollments.add(creator_enrollment)

        # 12. Retornar DTO de respuesta
        return self._respuesta(competition)

    @staticmethod
    def _ajustes_de_stroke_play(request: CreateCompetitionRequestDTO) -> dict[str, Any]:
        """Lo que llega de stroke play, tal cual: la pieza pone los valores por defecto."""
        if request.stroke_play is None:
            return {}
        # Mandar `stroke_play`, aunque venga vacío, ya es pedir algo que una Ryder no tiene
        if request.tournament_type.has_teams:
            raise TournamentTypeError(RYDER_SIN_STROKE_PLAY)
        return {
            "category_limits": request.stroke_play.category_limits,
            "max_matchdays_per_player": request.stroke_play.max_matchdays_per_player,
            "overall_standing": request.stroke_play.overall_standing,
            "category_count": request.stroke_play.category_count,
        }

    @staticmethod
    def _respuesta(competition: Competition) -> CreateCompetitionResponseDTO:
        """La competición recién creada, para la respuesta."""
        return CreateCompetitionResponseDTO(
            id=competition.id.value,
            creator_id=competition.creator_id.value,
            name=str(competition.name),
            status=competition.status.value,
            start_date=competition.dates.start_date,
            end_date=competition.dates.end_date,
            # Location
            country_code=competition.location.main_country.value,
            secondary_country_code=(
                competition.location.adjacent_country_1.value
                if competition.location.adjacent_country_1
                else None
            ),
            tertiary_country_code=(
                competition.location.adjacent_country_2.value
                if competition.location.adjacent_country_2
                else None
            ),
            location=str(competition.location),
            # Play Mode
            play_mode=competition.play_mode.value,
            # Config
            max_players=competition.max_players,
            max_playing_handicap=competition.max_playing_handicap,
            enrollment_opens_days_before=competition.enrollment_opens_days_before,
            visibility=str(competition.visibility),
            # Tipo de torneo y lo de la Ryder (vacío si no lo es)
            **CompetitionDTOMapper.tournament_fields(competition),
            # Timestamps
            created_at=competition.created_at,
            updated_at=competition.updated_at,
        )
