"""
Los proveedores de la agenda, los sobres y la generación de partidos de la Ryder: fuera de
`competicion_juego` por el tope de líneas de cada submódulo.
"""

import contextlib
import logging

from fastapi import Depends, HTTPException, Request

from src.config.dependencies.comun import (
    get_amigos,
    get_buzon_de_avisos,
    get_competition_activity_publisher,
    get_competition_uow,
    get_current_user_optional,
    get_eventos_de_amigos,
    get_golf_course_uow,
    get_handicap_service,
    get_scoring_service,
    get_uow,
    security,
)
from src.config.terms_guard import TermsNotAcceptedError
from src.modules.competition.application.ports.amigos_interface import AmigosInterface
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.ports.eventos_de_amigos_interface import (
    EventosDeAmigosInterface,
)
from src.modules.competition.application.services.envelope_desk import EnvelopeDesk
from src.modules.competition.application.use_cases.configure_schedule_use_case import (
    ConfigureScheduleUseCase,
)
from src.modules.competition.application.use_cases.generate_matches_use_case import (
    GenerateMatchesUseCase,
)
from src.modules.competition.application.use_cases.get_envelopes_use_case import (
    GetEnvelopesUseCase,
)
from src.modules.competition.application.use_cases.get_schedule_use_case import (
    GetScheduleUseCase,
)
from src.modules.competition.application.use_cases.list_my_pending_envelopes_use_case import (
    ListMyPendingEnvelopesUseCase,
)
from src.modules.competition.application.use_cases.list_my_sessions_without_matches_use_case import (
    ListMySessionsWithoutMatchesUseCase,
)
from src.modules.competition.application.use_cases.reset_envelopes_use_case import (
    ResetEnvelopesUseCase,
)
from src.modules.competition.application.use_cases.reveal_envelopes_use_case import (
    RevealEnvelopesUseCase,
)
from src.modules.competition.application.use_cases.submit_envelope_use_case import (
    SubmitEnvelopeUseCase,
)
from src.modules.competition.application.use_cases.ve_la_competicion_use_case import (
    VeLaCompeticionUseCase,
)
from src.modules.competition.application.use_cases.ve_la_inscripcion_use_case import (
    VeLaInscripcionUseCase,
)
from src.modules.competition.application.use_cases.ve_la_ronda_use_case import VeLaRondaUseCase
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.schedule_format_service import (
    ScheduleFormatService,
)
from src.modules.competition.domain.services.scoring_service import ScoringService
from src.modules.competition.infrastructure.services.competition_timezone_from_course import (
    CompetitionTimezoneFromCourse,
)
from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.services.handicap_service import HandicapService
from src.shared.domain.services.playing_handicap_calculator import (
    PlayingHandicapCalculator,
)


def get_get_schedule_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    gc_uow: GolfCourseUnitOfWorkInterface = Depends(get_golf_course_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    scoring_service: ScoringService = Depends(get_scoring_service),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
    amigos: AmigosInterface = Depends(get_amigos),
    eventos: EventosDeAmigosInterface = Depends(get_eventos_de_amigos),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> GetScheduleUseCase:
    """GetScheduleUseCase, con la mesa de sobres: mirar la agenda abre los que ya tocan (BE #367)."""
    return GetScheduleUseCase(
        uow,
        gc_uow.golf_courses,
        sobres=EnvelopeDesk(
            uow,
            user_uow.users,
            timezone_service=CompetitionTimezoneFromCourse(gc_uow.golf_courses, uow.competitions),
            generador=_generador_al_abrir(uow, gc_uow, user_uow, scoring_service, actividad),
            buzon=buzon,
        ),
        amigos=amigos,
        eventos=eventos,
    )


def get_configure_schedule_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> ConfigureScheduleUseCase:
    """Proveedor del caso de uso ConfigureScheduleUseCase (olvida en Actividad lo sustituido)."""
    return ConfigureScheduleUseCase(
        uow, schedule_format_service=ScheduleFormatService(), actividad=actividad, buzon=buzon
    )


def _construir_generador(
    uow, gc_uow, user_uow, scoring_service, *, buzon, handicap_service=None, actividad=None
) -> GenerateMatchesUseCase:
    """El único sitio que monta GenerateMatchesUseCase: «Generar» y los sobres (BE #361)."""
    return GenerateMatchesUseCase(
        uow=uow,
        golf_course_repository=gc_uow.golf_courses,
        user_repository=user_uow.users,
        handicap_calculator=PlayingHandicapCalculator(),
        scoring_service=scoring_service,
        handicap_service=handicap_service,
        actividad=actividad,
        buzon=buzon,
    )


def _generador_al_abrir(
    uow, gc_uow, user_uow, scoring_service, actividad=None
) -> GenerateMatchesUseCase:
    """Lo que crea los partidos al abrirse los sobres (BE #361).

    Sobre la MISMA Unit of Work que el caso de uso de los sobres: abrirlos y
    crear los partidos van en una transaccion. Sin servicio de handicap: al
    abrir no se pregunta a la RFEG, que seria una llamada de red por jugador
    dentro de la lectura de la pantalla.
    """
    # Sin buzón a propósito: el número de lo que abre lo encola la mesa de sobres (o quien
    # abre a mano), una vez y al final de su transacción (ADR-063)
    return _construir_generador(
        uow, gc_uow, user_uow, scoring_service, buzon=SIN_AVISOS, actividad=actividad
    )


def get_list_my_sessions_without_matches_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
) -> ListMySessionsWithoutMatchesUseCase:
    """Proveedor del caso de uso ListMySessionsWithoutMatchesUseCase (BE #361)."""
    return ListMySessionsWithoutMatchesUseCase(uow)


def get_submit_envelope_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    gc_uow: GolfCourseUnitOfWorkInterface = Depends(get_golf_course_uow),
    scoring_service: ScoringService = Depends(get_scoring_service),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> SubmitEnvelopeUseCase:
    """SubmitEnvelopeUseCase (FE #655), con la zona: entregar mira el plazo de la sesión."""
    return SubmitEnvelopeUseCase(
        uow,
        user_uow.users,
        timezone_service=CompetitionTimezoneFromCourse(gc_uow.golf_courses, uow.competitions),
        generador=_generador_al_abrir(uow, gc_uow, user_uow, scoring_service, actividad),
        buzon=buzon,
    )


def get_envelopes_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    gc_uow: GolfCourseUnitOfWorkInterface = Depends(get_golf_course_uow),
    scoring_service: ScoringService = Depends(get_scoring_service),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> GetEnvelopesUseCase:
    """GetEnvelopesUseCase (FE #655), con la zona: mirarlos los abre a su hora (6 h antes)."""
    return GetEnvelopesUseCase(
        uow,
        user_uow.users,
        timezone_service=CompetitionTimezoneFromCourse(gc_uow.golf_courses, uow.competitions),
        generador=_generador_al_abrir(uow, gc_uow, user_uow, scoring_service, actividad),
        buzon=buzon,
    )


def get_reveal_envelopes_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    gc_uow: GolfCourseUnitOfWorkInterface = Depends(get_golf_course_uow),
    scoring_service: ScoringService = Depends(get_scoring_service),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> RevealEnvelopesUseCase:
    """
    RevealEnvelopesUseCase (FE #655): los usuarios, para el hándicap del sobre que haya
    que rellenar; la zona, porque sin ella la sesión no se abre sola y el organizador
    conserva la llave.
    """
    return RevealEnvelopesUseCase(
        uow,
        user_uow.users,
        timezone_service=CompetitionTimezoneFromCourse(gc_uow.golf_courses, uow.competitions),
        generador=_generador_al_abrir(uow, gc_uow, user_uow, scoring_service, actividad),
        buzon=buzon,
    )


def get_list_my_pending_envelopes_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    gc_uow: GolfCourseUnitOfWorkInterface = Depends(get_golf_course_uow),
) -> ListMyPendingEnvelopesUseCase:
    """Proveedor del caso de uso ListMyPendingEnvelopesUseCase (FE #655).

    La hora la pone el SERVIDOR: con la del movil, un telefono atrasado
    resucitaria avisos de sesiones ya jugadas. Y la zona del campo es lo que
    convierte la franja en una hora, que es contra lo que se mide el plazo.
    """
    return ListMyPendingEnvelopesUseCase(
        uow,
        timezone_service=CompetitionTimezoneFromCourse(gc_uow.golf_courses, uow.competitions),
    )


def get_reset_envelopes_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> ResetEnvelopesUseCase:
    """ResetEnvelopesUseCase (FE #655): sin zona, solo mira que no se haya jugado nada."""
    return ResetEnvelopesUseCase(uow, user_uow.users, actividad=actividad, buzon=buzon)


def get_generate_matches_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    gc_uow: GolfCourseUnitOfWorkInterface = Depends(get_golf_course_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    scoring_service: ScoringService = Depends(get_scoring_service),
    handicap_service: HandicapService = Depends(get_handicap_service),
    actividad: CompetitionActivityPublisherInterface = Depends(get_competition_activity_publisher),
    buzon: IBuzonDeAvisos = Depends(get_buzon_de_avisos),
) -> GenerateMatchesUseCase:
    """Proveedor del caso de uso GenerateMatchesUseCase (cross-module: Competition + GolfCourse + User)."""
    return _construir_generador(
        uow,
        gc_uow,
        user_uow,
        scoring_service,
        buzon=buzon,
        handicap_service=handicap_service,
        actividad=actividad,
    )


def get_ve_la_competicion_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
) -> VeLaCompeticionUseCase:
    """Si quien mira ve un torneo privado por su id (11 dic 2026)."""
    return VeLaCompeticionUseCase(uow)


def get_ve_la_ronda_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
) -> VeLaRondaUseCase:
    """Si quien mira ve el torneo de una ronda (11 dic 2026)."""
    return VeLaRondaUseCase(uow)


def get_ve_la_inscripcion_use_case(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
) -> VeLaInscripcionUseCase:
    """Si quien mira ve el torneo de una inscripción (11 dic 2026)."""
    return VeLaInscripcionUseCase(uow)


async def get_current_user_si_vale(
    request: Request,
    credentials: str | None = Depends(security),
    uow: UserUnitOfWorkInterface = Depends(get_uow),
) -> UserResponseDTO | None:
    """
    El usuario de la sesión para el resumen público (`/summary`, ADR-066). Sin token, un
    visitante (None). Con un token caducado o inválido, el 401 de siempre, como
    `get_current_user_optional`: la web refresca la sesión y repite, igual que con la
    clasificación de la misma página. Sin los Términos vigentes aceptados, un visitante (el
    resumen no es de la cuenta). Un fallo inesperado al leerla (la BD), también un
    visitante, con un aviso en el log y la sesión de BD de la petición deshecha: leer la
    sesión no convierte el resumen en un 500 (el resto de la petición, como leer la
    competición, puede fallar como en cualquier ruta).
    """
    try:
        return await get_current_user_optional(request, credentials, uow)
    except HTTPException:
        raise
    except TermsNotAcceptedError:
        return None
    except Exception as fallo:
        # Solo el tipo: el mensaje podría llevar algo de la cookie
        logging.getLogger(__name__).warning(
            "No se pudo leer la sesión del resumen público (%s): como a un visitante",
            type(fallo).__name__,
        )
        # La sesión de BD es la de toda la petición: sin deshacerla, el resumen caería
        # luego con `PendingRollbackError`. Si deshacerla también falla, sigue sin sesión
        with contextlib.suppress(Exception):
            await uow.rollback()
        return None
