"""
El reintento de las revocaciones de Apple, cada minuto (ADR-060).

Como la limpieza de sesiones: una tarea del propio proceso de la API con candado de
Postgres, para que con varios procesos solo reintente uno. Cada vuelta, una tanda en su
propia sesión. Con Apple apagado no hace nada. Se arranca en el `lifespan` en PRO y en el
Kind; en los tests nunca.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.config.candado_de_postgres import con_candado
from src.modules.user.application.ports.apple_sign_in_service_interface import (
    IAppleSignInService,
)
from src.modules.user.application.ports.cifrado_de_secretos_port import ICifradoDeSecretos
from src.modules.user.application.services.reintenta_las_revocaciones import (
    ReintentaLasRevocaciones,
    ResumenDeLaVuelta,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.unit_of_work import (
    SQLAlchemyUnitOfWork,
)

logger = logging.getLogger(__name__)

# Su propio candado: distinto del de la limpieza (511_2026) y los demás
CANDADO_DEL_REINTENTO = 3012_2026
# Cada minuto: la espera más corta tras un fallo
INTERVALO_SEGUNDOS = 60


def piezas_de_apple() -> tuple[IAppleSignInService | None, ICifradoDeSecretos | None]:
    """El servicio de Apple (el del proceso) y el cifrado, o None con Apple apagado."""
    from src.config.dependencies import (  # noqa: PLC0415 - la composition root, al usarse
        get_apple_sign_in_service,
        get_cifrado_de_secretos,
    )

    return get_apple_sign_in_service(), get_cifrado_de_secretos()


class ReintentoDeRevocaciones:
    """Una vuelta por minuto sobre la cola de revocaciones de Apple."""

    def __init__(
        self,
        fabrica: async_sessionmaker[AsyncSession],
        piezas: Callable[[], tuple[IAppleSignInService | None, ICifradoDeSecretos | None]],
        esperar: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        """
        Args:
            fabrica: Las sesiones de BD fuera de una petición
            piezas: El servicio de Apple y el cifrado, o None con Apple apagado (se piden
                en cada vuelta: la configuración manda)
            esperar: La espera entre vueltas (los tests la cambian)
        """
        self._fabrica = fabrica
        self._piezas = piezas
        self._esperar = esperar

    async def vigilar(self) -> None:
        """Hasta que la app se apague. Una vuelta que falla no para las siguientes."""
        while True:
            try:
                resumen = await self.vuelta()
                if resumen and (resumen.revocadas or resumen.fallidas):
                    logger.info(
                        "Apple revocation retry: %s done, %s failed",
                        resumen.revocadas,
                        resumen.fallidas,
                    )
            except Exception:
                logger.exception("Apple revocation retry failed; trying again in a minute")
            await self._esperar(INTERVALO_SEGUNDOS)

    async def vuelta(self) -> ResumenDeLaVuelta | None:
        """Una vuelta, o None si Apple está apagado u otro proceso tiene el candado."""
        apple, cifrado = self._piezas()
        if apple is None or cifrado is None:
            return None

        async def _tanda() -> ResumenDeLaVuelta:
            async with self._fabrica() as sesion:
                return await ReintentaLasRevocaciones(
                    SQLAlchemyUnitOfWork(sesion), apple, cifrado
                ).vuelta()

        return await con_candado(self._fabrica.kw["bind"], CANDADO_DEL_REINTENTO, _tanda)
