"""
El cierre de las partidas de stroke play que nadie termina, cada hora (28 dic 2026).

Vive aquí, en la raíz de composición, porque cruza módulos: cierra en
`competition`, mira la zona del campo en `golf_course` y refresca el número del
icono (`user`), como al cerrar la franja a mano.

Una tarea del propio proceso de la API, como el cierre de las partidas rápidas,
con su candado de Postgres: con varios procesos, solo uno cierra. Se arranca en
el `lifespan` en PRO y en el Kind; en los tests (`TESTING=true`) nunca.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.config.candado_de_postgres import con_candado
from src.config.dependencies.comun import buzon_sobre
from src.modules.competition.application.use_cases.cerrar_franjas_pasadas_de_plazo_use_case import (
    CerrarFranjasPasadasDePlazoUseCase,
    ClosedTeeWindows,
)
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.competition.infrastructure.persistence.sqlalchemy.competition_unit_of_work import (
    SQLAlchemyCompetitionUnitOfWork,
)
from src.modules.competition.infrastructure.services.competition_timezone_from_course import (
    CompetitionTimezoneFromCourse,
)
from src.modules.golf_course.infrastructure.persistence.sqlalchemy.golf_course_unit_of_work import (
    SQLAlchemyGolfCourseUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_en_utc

logger = logging.getLogger(__name__)

# El candado del cierre: un número cualquiera, siempre el mismo y distinto de
# los de las demás tareas
CANDADO_DEL_CIERRE_DE_FRANJAS = 2812_2026

INTERVALO_SEGUNDOS = 60 * 60


def cierre_de_franjas_activado(entorno: Mapping[str, str]) -> bool:
    """Siempre, salvo en los tests."""
    return entorno.get("TESTING", "").lower() != "true"


class CierreDeFranjas:
    """Una vuelta por hora: cierra las partidas de las franjas a las que les pasó el plazo."""

    def __init__(
        self,
        fabrica: async_sessionmaker[AsyncSession],
        esperar: Callable[[float], Awaitable[None]] = asyncio.sleep,
        reloj: Callable[[], datetime] = ahora_en_utc,
    ):
        self._fabrica = fabrica
        self._esperar = esperar
        self._reloj = reloj
        # Las que ya fallaron en este proceso: su traza, una vez
        self._fallos: set[RoundId] = set()

    async def vigilar(self) -> None:
        """Hasta que la app se apague (se cancela la tarea). Una vuelta que falla no para las siguientes."""
        while True:
            try:
                resumen = await self.vuelta()
                if resumen and (resumen.groups or resumen.failed):
                    logger.info(
                        "Tee groups closed on their own: %s groups in %s windows, %s failed",
                        resumen.groups,
                        resumen.windows,
                        resumen.failed,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("A pass of the tee group closing failed")
            await self._esperar(INTERVALO_SEGUNDOS)

    async def vuelta(self) -> ClosedTeeWindows | None:
        """Una vuelta, o None si otro proceso tiene el candado."""
        return await con_candado(
            self._fabrica.kw["bind"], CANDADO_DEL_CIERRE_DE_FRANJAS, self._cierra
        )

    async def _cierra(self) -> ClosedTeeWindows:
        async with self._fabrica() as sesion:
            uow = SQLAlchemyCompetitionUnitOfWork(sesion)
            return await CerrarFranjasPasadasDePlazoUseCase(
                uow,
                CompetitionTimezoneFromCourse(
                    SQLAlchemyGolfCourseUnitOfWork(sesion).golf_courses, uow.competitions
                ),
                reloj=self._reloj,
                # Sobre la sesión del cierre: el número va en su transacción (ADR-063)
                buzon=buzon_sobre(sesion),
                fallos_conocidos=self._fallos,
            ).execute()
