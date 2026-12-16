"""
Proveedores de compartir por WhatsApp (ADR-068).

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
    get_scoring_service,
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
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.services.scoring_service import ScoringService
from src.modules.share.application.ports.lectura_port import (
    IDestinosDeLosCompartidos,
    ILectorDeClasificaciones,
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
    DestinosDeCompetitionAdapter,
    LectorDeClasificacionesAdapter,
)
from src.modules.share.infrastructure.adapters.referencias_de_los_compartidos import (
    ReferenciasDeLosCompartidos,
)
from src.modules.share.infrastructure.imagen.pintor_svg import PintorSvg
from src.modules.share.infrastructure.persistence.sqlalchemy.share_unit_of_work import (
    SQLAlchemyShareUnitOfWork,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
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
) -> ILectorDeClasificaciones:
    """Las clasificaciones con los casos de uso de competition y su llave (privada ≠ secreta)."""
    return LectorDeClasificacionesAdapter(
        uow=uow,
        leaderboard=GetLeaderboardUseCase(uow, user_uow.users, scoring_service, eventos=eventos),
        general=ClasificacionGeneralUseCase(
            uow=uow, user_repository=user_uow.users, eventos=eventos
        ),
        franja=ClasificacionDeLaFranjaUseCase(
            uow=uow, user_repository=user_uow.users, eventos=eventos
        ),
    )


def get_destinos_de_los_compartidos(
    uow: CompetitionUnitOfWorkInterface = Depends(get_competition_uow),
) -> IDestinosDeLosCompartidos:
    """Si el torneo, la franja o el partido siguen existiendo."""
    return DestinosDeCompetitionAdapter(uow)


def get_create_share_use_case(
    uow: ShareUnitOfWorkInterface = Depends(get_share_uow),
    user_uow: UserUnitOfWorkInterface = Depends(get_uow),
    lector: ILectorDeClasificaciones = Depends(get_lector_de_clasificaciones),
    referencias: IReferenciasDeLosCompartidos = Depends(get_referencias_de_los_compartidos),
    sitio: str = Depends(get_sitio_de_los_compartidos),
) -> CreateShareUseCase:
    """Compartir una clasificación."""
    return CreateShareUseCase(uow, user_uow, lector, referencias, sitio)


def get_public_share_use_case(
    uow: ShareUnitOfWorkInterface = Depends(get_share_uow),
    destinos: IDestinosDeLosCompartidos = Depends(get_destinos_de_los_compartidos),
    referencias: IReferenciasDeLosCompartidos = Depends(get_referencias_de_los_compartidos),
) -> GetPublicShareUseCase:
    """La ficha pública (y la tarjeta)."""
    return GetPublicShareUseCase(uow, destinos, referencias)


def get_share_image_use_case(
    uow: ShareUnitOfWorkInterface = Depends(get_share_uow),
    destinos: IDestinosDeLosCompartidos = Depends(get_destinos_de_los_compartidos),
    referencias: IReferenciasDeLosCompartidos = Depends(get_referencias_de_los_compartidos),
    pintor: IPintorDeImagenes = Depends(get_pintor_de_imagenes),
    cache_de_imagenes: CacheDeImagenes = Depends(get_cache_de_imagenes),
) -> GetShareImageUseCase:
    """La imagen."""
    return GetShareImageUseCase(uow, destinos, referencias, pintor, cache_de_imagenes)
