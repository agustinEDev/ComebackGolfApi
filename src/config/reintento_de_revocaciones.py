"""
El reintento de las revocaciones de Apple, cada minuto (ADR-060).

Como la limpieza de sesiones, una tarea del propio proceso de la API, pero sin llamar a
Apple con nada bloqueado:
1. Con el candado de Postgres y en una sesión corta: borra las agotadas hace más de 30
   días y, una vez al día por proceso, avisa a Sentry de cuántas hay agotadas (un aviso,
   sin datos de nadie), cada cosa sin parar la vuelta si falla; luego reclama una tanda
   (las marca suyas 10 minutos y confirma). Suelta el candado.
2. Sin candado ni transacción abierta: llama a Apple con cada una y apunta cada resultado
   en su transacción corta (otra sesión).

Se arranca en el `lifespan` con su propia condición: fuera de los tests y con Apple
configurado (`reintento_activado`).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, datetime

import sentry_sdk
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
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.infrastructure.persistence.sqlalchemy.unit_of_work import (
    SQLAlchemyUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

# Su propio candado: distinto del de la limpieza (511_2026) y los demás
CANDADO_DEL_REINTENTO = 3012_2026
# Cada minuto: la espera más corta tras un fallo
INTERVALO_SEGUNDOS = 60

Piezas = tuple[IAppleSignInService | None, ICifradoDeSecretos | None]


def reintento_activado(entorno: Mapping[str, str], apple_habilitado: bool) -> bool:
    """Con Apple configurado y fuera de los tests (la regla de las demás tareas)."""
    return apple_habilitado and entorno.get("TESTING", "").lower() != "true"


def piezas_de_apple() -> Piezas:
    """El servicio de Apple (el del proceso) y el cifrado, o None con Apple apagado."""
    from src.config.dependencies import (  # noqa: PLC0415 - la composition root, al usarse
        get_apple_sign_in_service,
        get_cifrado_de_secretos,
    )

    return get_apple_sign_in_service(), get_cifrado_de_secretos()


def avisa_a_sentry(agotadas: int) -> None:
    """El aviso diario de las agotadas: un número, sin datos de nadie."""
    sentry_sdk.capture_message(
        f"Apple revocations given up and still queued: {agotadas}", level="warning"
    )


class ReintentoDeRevocaciones:
    """Una vuelta por minuto sobre la cola de revocaciones de Apple."""

    def __init__(
        self,
        fabrica: async_sessionmaker[AsyncSession],
        piezas: Callable[[], Piezas],
        esperar: Callable[[float], Awaitable[None]] = asyncio.sleep,
        *,
        avisa: Callable[[int], None] = avisa_a_sentry,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        """
        Args:
            fabrica: Las sesiones de BD fuera de una petición
            piezas: El servicio de Apple y el cifrado, o None con Apple apagado
            esperar: La espera entre vueltas (los tests la cambian)
            avisa: El aviso diario de cuántas hay agotadas (si hay alguna)
            reloj: La hora de ahora, sin zona
        """
        self._fabrica = fabrica
        self._piezas = piezas
        self._esperar = esperar
        self._avisa = avisa
        self._reloj = reloj
        self._ultimo_aviso: date | None = None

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

        def _servicio(sesion: AsyncSession) -> ReintentaLasRevocaciones:
            return ReintentaLasRevocaciones(
                SQLAlchemyUnitOfWork(sesion), apple, cifrado, reloj=self._reloj
            )

        async def _con_el_candado() -> list[RevocacionPendiente]:
            async with self._fabrica() as sesion:
                servicio = _servicio(sesion)
                # Antes de reclamar, y sin parar la vuelta si fallan: un fallo aquí nunca
                # deja filas reclamadas sin intentar
                await self._purga(servicio)
                await self._aviso_diario(servicio)
                return await servicio.reclama()

        reclamadas = await con_candado(
            self._fabrica.kw["bind"], CANDADO_DEL_REINTENTO, _con_el_candado
        )
        if reclamadas is None:
            return None
        # Ya sin candado ni transacción: Apple, y cada resultado en la suya
        async with self._fabrica() as sesion:
            return await _servicio(sesion).procesa(reclamadas)

    async def _purga(self, servicio: ReintentaLasRevocaciones) -> None:
        """Las agotadas hace más de 30 días, fuera. Si falla, solo un aviso en el log."""
        try:
            await servicio.purga_las_agotadas()
        except Exception as error:
            logger.warning("Apple revocation purge failed: %s", type(error).__name__)

    async def _aviso_diario(self, servicio: ReintentaLasRevocaciones) -> None:
        """
        Una vez al día POR PROCESO (con varios, uno por cada uno), cuántas hay agotadas, si
        hay alguna. El día solo se da por avisado si se pudo contar y el aviso salió (o no
        había ninguna): si algo falla, se repite en la vuelta siguiente, sin parar la tanda.
        """
        hoy = self._reloj().date()
        if self._ultimo_aviso == hoy:
            return
        try:
            agotadas = await servicio.cuenta_las_agotadas()
        except Exception as error:
            logger.warning("Apple revocation count failed: %s", type(error).__name__)
            return
        if agotadas:
            try:
                self._avisa(agotadas)
            except Exception as error:
                # Sin aviso, el día no se da por avisado: se repite en la vuelta siguiente
                logger.warning("Apple revocation notice failed: %s", type(error).__name__)
                return
        self._ultimo_aviso = hoy
