"""
Proveedores de compartir por WhatsApp (ADR-069).

Todo sobre la sesión de la petición. Las clasificaciones se leen con los casos de uso de
competition, construidos aquí (los proveedores de cada contexto solo comparten `comun`).
El pintor es uno por proceso: su semáforo limita las imágenes que se pintan a la vez.
"""

from functools import cache

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.dependencies.comun import (
    get_competition_uow,
    get_db_session,
    get_eventos_de_amigos,
    get_get_player_stats_use_case,
    get_golf_course_uow,
    get_match_play_scoring,
    get_quick_match_uow,
    get_scoring_service,
    get_social_uow,
    get_uow,
)
from src.config.settings import settings
from src.modules.competition.application.ports.eventos_de_amigos_interface import (
    EventosDeAmigosInterface,
)
from src.modules.competition.application.use_cases.clasificaciones_use_case import (
    ClasificacionDeLaFranjaUseCase,
    ClasificacionGeneralUseCase,
)
from src.modules.competition.application.use_cases.get_leaderboard_use_case import (
    GetLeaderboardUseCase,
)
from src.modules.competition.application.use_cases.get_scoring_view_use_case import (
    GetScoringViewUseCase,
)
from src.modules.competition.application.use_cases.ver_anotacion_de_partida_use_case import (
    VerAnotacionDePartidaUseCase,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.scoring_service import ScoringService
from src.modules.competition.infrastructure.services.competition_timezone_from_course import (
    CompetitionTimezoneFromCourse,
)
from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.quick_match.application.use_cases.get_shared_quick_match_use_case import (
    GetSharedQuickMatchUseCase,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.services.scoring_coverage_service import (
    ScoringCoverageService,
)
from src.modules.share.application.ports.lectura_port import (
    IDestinosDeLosCompartidos,
    ILectorDeLoCompartido,
    IPerfilesALaVista,
)
from src.modules.share.application.ports.servicios_port import (
    IPintorDeImagenes,
    IReferenciasDeLosCompartidos,
)
from src.modules.share.application.services.cache_de_imagenes import CacheDeImagenes
from src.modules.share.application.use_cases.create_share_use_case import CreateShareUseCase
from src.modules.share.application.use_cases.get_public_share_use_case import (
    GetPublicShareUseCase,
)
from src.modules.share.application.use_cases.get_share_image_use_case import (
    GetShareImageUseCase,
)
from src.modules.share.domain.repositories.share_unit_of_work_interface import (
    ShareUnitOfWorkInterface,
)
from src.modules.share.infrastructure.adapters.clasificaciones_de_competition_adapter import (
    LectorDeClasificacionesAdapter,
)
from src.modules.share.infrastructure.adapters.destinos_adapter import DestinosAdapter
from src.modules.share.infrastructure.adapters.estadisticas_adapter import (
    LectorDeEstadisticasAdapter,
)
from src.modules.share.infrastructure.adapters.lector_adapter import LectorAdapter
from src.modules.share.infrastructure.adapters.partida_rapida_adapter import (
    ComoAcaboLaPartidaRapida,
    LectorDePartidaRapidaAdapter,
)
from src.modules.share.infrastructure.adapters.perfiles_adapter import PerfilesALaVistaAdapter
from src.modules.share.infrastructure.adapters.referencias_de_los_compartidos import (
    ReferenciasDeLosCompartidos,
)
from src.modules.share.infrastructure.adapters.tarjetas_de_competition_adapter import (
    LectorDeTarjetasDeTorneoAdapter,
)
from src.modules.share.infrastructure.imagen.pintor_svg import PintorSvg
from src.modules.share.infrastructure.persistence.sqlalchemy.share_unit_of_work import (
    SQLAlchemyShareUnitOfWork,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.user.application.use_cases.get_player_stats_use_case import (
    GetPlayerStatsUseCase,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.shared.domain.services.match_play_scoring import MatchPlayScoring
from src.shared.infrastructure.http.dominio_de_las_cookies import web_principal


def get_share_uow(session: AsyncSession = Depends(get_db_session)) -> ShareUnitOfWorkInterface:
    """La unidad de trabajo de los compartidos, sobre la sesión de la petición."""
    return SQLAlchemyShareUnitOfWork(session)


def get_sitio_de_los_compartidos() -> str:
    """La web de los enlaces /c/: la primera de `FRONTEND_URL` (como los de /i/)."""
    return web_principal(settings.FRONTEND_URL)


def get_referencias_de_los_compartidos() -> IReferenciasDeLosCompartidos:
    """Las referencias aleatorias y su huella."""
    return ReferenciasDeLosCompartidos()


@cache
def get_pintor_de_imagenes() -> IPintorDeImagenes:
    """Uno por proceso: su semáforo vale para todas las peticiones."""
    return PintorSvg()


@cache
def get_cache_de_imagenes() -> CacheDeImagenes:
    """Una por proceso: las últimas imágenes pintadas."""
    return CacheDeImagenes()


def get_lector_de_clasificaciones(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    scoring_service: ScoringService = Depends(get_scoring_service),
    eventos: EventosDeAmigosInterface = Depends(get_eventos_de_amigos),
    gc_uow: GolfCourseUnitOfWorkInterface = Depends(get_golf_course_uow),
    quick_match_uow: QuickMatchUnitOfWorkInterface = Depends(get_quick_match_uow),
    social_uow: SocialUnitOfWorkInterface = Depends(get_social_uow),
    match_play: MatchPlayScoring = Depends(get_match_play_scoring),
    estadisticas: GetPlayerStatsUseCase = Depends(get_get_player_stats_use_case),
) -> ILectorDeLoCompartido:
    """
    Cada cosa con los casos de uso de su módulo y su llave (privada ≠ secreta): las
    clasificaciones y las tarjetas de los torneos, la partida rápida y las estadísticas.
    """
    clasificaciones = LectorDeClasificacionesAdapter(
        uow=uow,
        leaderboard=GetLeaderboardUseCase(uow, user_uow.users, scoring_service, eventos=eventos),
        general=ClasificacionGeneralUseCase(
            uow=uow, user_repository=user_uow.users, eventos=eventos
        ),
        franja=ClasificacionDeLaFranjaUseCase(
            uow=uow, user_repository=user_uow.users, eventos=eventos
        ),
    )
    tarjetas = LectorDeTarjetasDeTorneoAdapter(
        uow=uow,
        partido=GetScoringViewUseCase(
            uow, user_uow.users, scoring_service, gc_uow.golf_courses, eventos=eventos
        ),
        partida=VerAnotacionDePartidaUseCase(
            uow=uow,
            zonas=CompetitionTimezoneFromCourse(gc_uow.golf_courses, uow.competitions),
            user_repository=user_uow.users,
            golf_courses=gc_uow.golf_courses,
            eventos=eventos,
        ),
        social=social_uow,
    )
    rapida = LectorDePartidaRapidaAdapter(
        compartida=GetSharedQuickMatchUseCase(
            quick_match_uow, user_uow, social_uow, match_play, ScoringCoverageService(), gc_uow
        ),
        campos=gc_uow,
        como_acabo=ComoAcaboLaPartidaRapida(quick_match_uow, gc_uow, user_uow),
    )
    return LectorAdapter(
        clasificaciones=clasificaciones,
        tarjetas=tarjetas,
        rapida=rapida,
        estadisticas=LectorDeEstadisticasAdapter(estadisticas),
    )


def get_destinos_de_los_compartidos(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
    quick_match_uow: QuickMatchUnitOfWorkInterface = Depends(get_quick_match_uow),
) -> IDestinosDeLosCompartidos:
    """Si el torneo, la franja, el partido, la partida o la partida rápida siguen existiendo."""
    return DestinosAdapter(uow, quick_match_uow)


def get_perfiles_a_la_vista(
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    social_uow: SocialUnitOfWorkInterface = Depends(get_social_uow),
) -> IPerfilesALaVista:
    """Si quien mira llega al perfil de quien compartió unas estadísticas."""
    return PerfilesALaVistaAdapter(user_uow, social_uow)


def get_create_share_use_case(
    uow: ShareUnitOfWorkInterface = Depends(get_share_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    lector: ILectorDeLoCompartido = Depends(get_lector_de_clasificaciones),
    referencias: IReferenciasDeLosCompartidos = Depends(get_referencias_de_los_compartidos),
    sitio: str = Depends(get_sitio_de_los_compartidos),
) -> CreateShareUseCase:
    """Compartir una clasificación."""
    return CreateShareUseCase(uow, user_uow, lector, referencias, sitio)


def get_public_share_use_case(
    uow: ShareUnitOfWorkInterface = Depends(get_share_uow),
    destinos: IDestinosDeLosCompartidos = Depends(get_destinos_de_los_compartidos),
    referencias: IReferenciasDeLosCompartidos = Depends(get_referencias_de_los_compartidos),
    perfiles: IPerfilesALaVista = Depends(get_perfiles_a_la_vista),
) -> GetPublicShareUseCase:
    """La ficha pública (y la tarjeta)."""
    return GetPublicShareUseCase(uow, destinos, referencias, perfiles)


def get_share_image_use_case(
    uow: ShareUnitOfWorkInterface = Depends(get_share_uow),
    destinos: IDestinosDeLosCompartidos = Depends(get_destinos_de_los_compartidos),
    referencias: IReferenciasDeLosCompartidos = Depends(get_referencias_de_los_compartidos),
    pintor: IPintorDeImagenes = Depends(get_pintor_de_imagenes),
    cache_de_imagenes: CacheDeImagenes = Depends(get_cache_de_imagenes),
) -> GetShareImageUseCase:
    """La imagen."""
    return GetShareImageUseCase(uow, destinos, referencias, pintor, cache_de_imagenes)
