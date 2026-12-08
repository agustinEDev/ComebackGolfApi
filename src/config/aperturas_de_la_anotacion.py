"""
El aviso silencioso de lo que cambia el número del icono solo con la hora, cada minuto
(ADR-063).

- La anotación se abre sola a las 6:00, 12:00 o 18:00 en la zona del campo, o a la primera
  salida de una franja de stroke play: el número de sus jugadores sube sin causa.
- Una invitación sin responder caduca a su hora: el de su invitado baja sin causa.

Esta tarea, con su candado de Postgres, encola su BADGE una vez por apertura y por
caducidad (`AvisaDeLasAperturas`, `AvisaDeLasInvitacionesCaducadas`, cada una con su marca
en la misma transacción y en su propia sesión: si una falla, la otra sigue), y purga las
marcas viejas una vez por hora. Se arranca en el `lifespan` con avisos configurados (APNs
o FCM) y fuera de los tests, como el envío.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.config.candado_de_postgres import con_candado
from src.config.dependencies.comun import buzon_sobre
from src.modules.competition.application.services.avisa_de_las_aperturas import (
    AvisaDeLasAperturas,
    ResumenDeLasAperturas,
)
from src.modules.competition.application.services.avisa_de_las_invitaciones_caducadas import (
    AvisaDeLasInvitacionesCaducadas,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.aperturas_avisadas import (
    SQLAlchemyAperturasAvisadas,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.competition_unit_of_work import (
    SQLAlchemyCompetitionUnitOfWork,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.invitaciones_caducadas import (
    SQLAlchemyInvitacionesCaducadas,
)
from src.modules.competition.infrastructure.services.competition_timezone_from_course import (
    CompetitionTimezoneFromCourse,
)
from src.modules.golf_course.infrastructure.persistence.repositories.golf_course_repository import (
    GolfCourseRepository,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

# Su propio candado: distinto del del envío (412_2026) y de los demás
CANDADO_DE_LAS_APERTURAS = 612_2026
INTERVALO_SEGUNDOS = 60
PURGA_CADA = timedelta(hours=1)


class AperturasDeLaAnotacion:
    """Una vuelta por minuto: las aperturas que tocan, avisadas en silencio."""

    def __init__(
        self,
        fabrica: async_sessionmaker[AsyncSession],
        esperar: Callable[[float], Awaitable[None]] = asyncio.sleep,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._fabrica = fabrica
        self._esperar = esperar
        self._reloj = reloj
        self._ultima_purga: datetime | None = None

    def _servicio(self, sesion: AsyncSession) -> AvisaDeLasAperturas:
        uow = SQLAlchemyCompetitionUnitOfWork(sesion)
        return AvisaDeLasAperturas(
            uow,
            SQLAlchemyAperturasAvisadas(sesion),
            CompetitionTimezoneFromCourse(GolfCourseRepository(sesion), uow.competitions),
            buzon_sobre(sesion),
            reloj=self._reloj,
        )

    def _caducadas(self, sesion: AsyncSession) -> AvisaDeLasInvitacionesCaducadas:
        return AvisaDeLasInvitacionesCaducadas(
            SQLAlchemyCompetitionUnitOfWork(sesion),
            SQLAlchemyInvitacionesCaducadas(sesion),
            SQLAlchemyUserRepository(sesion),
            buzon_sobre(sesion),
            reloj=self._reloj,
        )

    async def vigilar(self) -> None:
        """Hasta que la app se apague. Una vuelta que falla no para las siguientes."""
        while True:
            try:
                resumen = await self.vuelta()
                if resumen and resumen.aperturas:
                    logger.info(
                        "Scoring openings notified: %s openings, %s players",
                        resumen.aperturas,
                        resumen.jugadores,
                    )
                if resumen and resumen.invitados:
                    logger.info("Expired invitations notified: %s players", resumen.invitados)
            except Exception:
                logger.exception("Scoring openings pass failed; trying again in a minute")
            await self._esperar(INTERVALO_SEGUNDOS)

    async def vuelta(self) -> ResumenDeLasAperturas | None:
        """Una vuelta, o None si otro proceso tiene el candado."""
        return await con_candado(self._fabrica.kw["bind"], CANDADO_DE_LAS_APERTURAS, self._avisa)

    async def _avisa(self) -> ResumenDeLasAperturas:
        purgar = self._toca_purgar()
        resumen = ResumenDeLasAperturas()
        async with self._fabrica() as sesion:
            servicio = self._servicio(sesion)
            if purgar:
                await self._purga(servicio, "Scoring openings")
            try:
                resumen = await servicio.execute()
            except Exception:
                logger.exception("Scoring openings pass failed; trying again in a minute")
        async with self._fabrica() as sesion:
            caducadas = self._caducadas(sesion)
            if purgar:
                await self._purga(caducadas, "Expired invitations")
            try:
                resumen.invitados = await caducadas.execute()
            except Exception:
                logger.exception("Expired invitations pass failed; trying again in a minute")
        return resumen

    def _toca_purgar(self) -> bool:
        """Una vez por hora (la primera vuelta, siempre)."""
        ahora = self._reloj()
        if self._ultima_purga is not None and ahora - self._ultima_purga < PURGA_CADA:
            return False
        self._ultima_purga = ahora
        return True

    @staticmethod
    async def _purga(
        servicio: AvisaDeLasAperturas | AvisaDeLasInvitacionesCaducadas, que: str
    ) -> None:
        """Si falla, solo un aviso en el log (se vuelve a intentar dentro de una hora)."""
        try:
            await servicio.purga()
        except Exception as error:
            logger.warning("%s purge failed: %s", que, type(error).__name__)
