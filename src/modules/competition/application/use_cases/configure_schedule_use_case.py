"""Caso de Uso: Configurar Schedule de la competición."""

from datetime import timedelta

from src.modules.competition.application.dto.round_match_dto import (
    ConfigureScheduleRequestDTO,
    ConfigureScheduleResponseDTO,
)
from src.modules.competition.application.exceptions import (
    AgendaNotEditableError,
    CompetitionNotFoundError,
    FranjaInvalidaError,
    NotCompetitionCreatorError,
    ScheduleAlreadyInPlayError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.franjas import comprobar_agenda
from src.modules.competition.application.services.numero_del_icono import numeros_de_la_ronda
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.schedule_format_service import ScheduleFormatService
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.competition.domain.value_objects.schedule_config_mode import ScheduleConfigMode
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.value_objects.user_id import UserId


class NoGolfCoursesError(Exception):
    """La competición no tiene campos de golf asociados."""

    pass


class ConfigureScheduleUseCase:
    """
    Caso de uso para configurar el schedule de la competición.

    AUTOMATIC: genera rondas según rotación de formato.
    - Sesiones se distribuyen: Fourball, Foursomes alternando, Singles siempre última
    - Se rotan campos de golf por display_order
    - Sesiones por día configurables (1-3, default 2)

    MANUAL: solo retorna ack (rondas se crean individualmente con CreateRoundUseCase).

    Elimina rondas existentes antes de re-configurar (AUTO).
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        schedule_format_service: ScheduleFormatService | None = None,
        actividad: CompetitionActivityPublisherInterface | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        """`actividad` olvida lo que Actividad guardaba de las sesiones sustituidas."""
        self._uow = uow
        # Las sesiones sustituidas: sus bloqueos y sus sobres (ADR-063)
        self._buzon = buzon
        self._format_service = schedule_format_service or ScheduleFormatService()
        self._actividad = AvisosDeActividad(actividad)

    async def execute(
        self, request: ConfigureScheduleRequestDTO, user_id: UserId, is_admin: bool = False
    ) -> ConfigureScheduleResponseDTO:
        async with self._uow:
            # 1. Buscar la competición
            competition_id = CompetitionId(request.competition_id)
            # Bloqueada: sustituir la agenda mientras otra petición genera los
            # partidos de una sesión la borraría con ellos dentro. Generar y
            # abrir sobres bloquean la misma fila
            competition = await self._uow.competitions.find_by_id_for_update(competition_id)

            if not competition:
                raise CompetitionNotFoundError(
                    f"No existe competición con ID {request.competition_id}"
                )

            # 2. Verificar creador
            if not is_admin and not competition.is_creator(user_id):
                raise NotCompetitionCreatorError("Solo el creador puede configurar el schedule")

            # 3. La agenda se propone desde que la competición existe (BE #365);
            #    las franjas de un stroke play, hasta iniciar (#251)
            comprobar_agenda(competition)

            # MANUAL mode: solo ack
            if request.mode == ScheduleConfigMode.MANUAL:
                return ConfigureScheduleResponseDTO(
                    competition_id=request.competition_id,
                    mode=ScheduleConfigMode.MANUAL.value,
                    rounds_created=0,
                    message="Modo MANUAL configurado. Cree rondas individualmente.",
                )

            # AUTOMATIC mode: reparte formatos de Ryder. En un stroke play las
            # franjas se crean una a una, cada una con su hoja de salidas (#251)
            if competition.stroke_play is not None:
                raise FranjaInvalidaError(
                    "La agenda automática es de la Ryder: en un Stableford o un Medal, "
                    "crea las franjas una a una con su hoja de salidas."
                )

            # AUTOMATIC mode
            # Empieza a contar desde el primer día: con el torneo en juego
            # repondría días ya jugados. Ahí, sesión a sesión. El manual no
            # crea ni borra nada, así que a él no le afecta
            if competition.status == CompetitionStatus.IN_PROGRESS:
                raise AgendaNotEditableError(
                    "Con el torneo en juego la agenda se cambia sesión a sesión"
                )
            # 4. Verificar campos de golf
            golf_courses = competition.golf_courses
            if not golf_courses:
                raise NoGolfCoursesError("La competición no tiene campos de golf asociados")

            # 5. Eliminar rondas existentes
            borradas = await self._vaciar_la_agenda(competition_id)

            # 6. Generar rondas automáticamente
            total_sessions = request.total_sessions or 3
            sessions_per_day = request.sessions_per_day or 2
            session_types = [SessionType.MORNING, SessionType.AFTERNOON, SessionType.EVENING]

            # Generar secuencia de formatos via domain service
            session_formats = self._format_service.build_format_sequence(total_sessions)

            # Con los equipos ya hechos, las sesiones nacen esperando partidos,
            # como al crear una suelta: si no, se quedaban esperando unos equipos
            # que ya estaban y nada las movía de ahí
            hay_equipos = (
                await self._uow.team_assignments.find_by_competition(competition_id) is not None
            )

            current_date = competition.dates.start_date
            rounds_created = 0
            session_in_day = 0

            for i in range(total_sessions):
                # Parar si pasamos del end_date
                if current_date > competition.dates.end_date:
                    break

                match_format = session_formats[i]

                # Seleccionar campo de golf (rotación por display_order)
                gc = golf_courses[i % len(golf_courses)]

                # Seleccionar tipo de sesión
                session_type = session_types[session_in_day]

                round_entity = Round.create(
                    competition_id=competition_id,
                    golf_course_id=gc.golf_course_id,
                    round_date=current_date,
                    session_type=session_type,
                    match_format=match_format,
                )
                if hay_equipos:
                    round_entity.mark_teams_assigned()
                await self._uow.rounds.add(round_entity)
                rounds_created += 1

                # Avanzar sesión/día
                session_in_day += 1
                if session_in_day >= sessions_per_day:
                    session_in_day = 0
                    current_date += timedelta(days=1)

            await self._buzon.encola(numeros_de_la_ronda(competition))

        # Ya guardado: Actividad olvida lo que tenia de las sesiones sustituidas
        # (revision final de bugs, 22 oct 2026), como al borrar una suelta
        for round_id in borradas:
            await self._actividad.round_deleted(competition_id, round_id)

        return ConfigureScheduleResponseDTO(
            competition_id=request.competition_id,
            mode=ScheduleConfigMode.AUTOMATIC.value,
            rounds_created=rounds_created,
            message=f"Schedule generado con {rounds_created} rondas.",
        )

    async def _vaciar_la_agenda(self, competition_id: CompetitionId) -> list[RoundId]:
        """Borra las sesiones que hay, para sustituirlas por las nuevas.

        Las SUSTITUYE todas, así que con alguna ya con partidos no se hace: se
        llevaría lo jugado (BE #365).

        Raises:
            ScheduleAlreadyInPlayError: Si alguna sesión ya tiene partidos
        """
        existing_rounds = await self._uow.rounds.find_by_competition(competition_id)
        if any(not r.can_modify() for r in existing_rounds):
            raise ScheduleAlreadyInPlayError(
                "Ya hay sesiones con partidos: la agenda automática las sustituiría "
                "todas. Cambia las sesiones una a una"
            )
        # Ninguna tiene partidos —lo acaba de comprobar—, y sus sobres se van
        # con ella en cascada
        for r in existing_rounds:
            await self._uow.rounds.delete(r.id)

        if existing_rounds:
            await self._uow.flush()  # Forzar DELETE antes de INSERT (unique constraint)
        return [r.id for r in existing_rounds]
