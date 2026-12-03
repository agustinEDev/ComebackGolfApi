"""
El reintento de la cola de revocaciones de Apple (ADR-060), sin llamar a Apple dentro de
una transacción ni con una fila bloqueada.

Una vuelta tiene tres pasos:
1. `reclama`: en una transacción corta, toma las que toca (sin agotar y pasada su espera,
   `SKIP LOCKED`) y las marca como suyas durante un plazo (10 minutos). Al confirmarla,
   ninguna otra vuelta las toma mientras tanto; si esta se cae, vuelven a tocar al acabar
   el plazo.
2. `procesa`: llama a Apple con cada una, sin transacción abierta, y apunta el resultado
   en una transacción corta por fila: revocada (Apple da 200 también si ya no valía) → sale de la
   cola; si no → un intento más, sumado en la base de datos, y la siguiente espera.
Antes de llamar a Apple, si el `sub` de la fila se ha vuelto a vincular a alguna cuenta,
se quita sin revocar: revocar cortaría la autorización del vínculo nuevo.
3. Las que llegan al máximo de intentos se dejan de intentar: ERROR en el log (llega a
   Sentry) con su id; nunca el token ni el client id. Solo si el fallo quedó guardado.

Las recién encoladas no tocan hasta pasados 2 minutos: hasta entonces las intenta quien
las encoló (IntentaLasRevocaciones), y así no se revocan dos veces a la vez.
"""

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from src.modules.user.application.ports.apple_sign_in_service_interface import (
    AppleRevocacionImposibleError,
    IAppleSignInService,
)
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
    ICifradoDeSecretos,
    SecretoIlegibleError,
)
from src.modules.user.application.services.intenta_las_revocaciones import (
    vuelto_a_vincular,
)
from src.modules.user.domain.entities.revocacion_pendiente import (
    MAXIMO_DE_INTENTOS,
    RevocacionPendiente,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

TANDA = 10
# Lo que una vuelta se queda con las que reclama: de sobra para 10 llamadas a Apple de
# 10 s como mucho cada fase (conectar, responder), con su transacción corta cada una
PLAZO_DE_LA_RECLAMACION = timedelta(minutes=10)
# Las agotadas se borran pasado este tiempo desde su último intento
CONSERVA_LAS_AGOTADAS = timedelta(days=30)


@dataclass
class ResumenDeLaVuelta:
    """Lo que hizo una vuelta."""

    revocadas: int = 0
    fallidas: int = 0
    # Quitadas sin revocar: su Apple se ha vuelto a vincular
    omitidas: int = 0
    agotadas: list[uuid.UUID] = field(default_factory=list)


class ReintentaLasRevocaciones:
    """El reintento, en transacciones cortas de su unidad de trabajo."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        apple: IAppleSignInService,
        cifrado: ICifradoDeSecretos,
        *,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
        tanda: int = TANDA,
    ):
        self._uow = uow
        self._apple = apple
        self._cifrado = cifrado
        self._reloj = reloj
        self._tanda = tanda

    async def reclama(self) -> list[RevocacionPendiente]:
        """Las que toca, marcadas como de esta vuelta, en una transacción corta."""
        ahora = self._reloj()
        async with self._uow:
            return await self._uow.apple_revocations.reclama(
                ahora, self._tanda, ahora + PLAZO_DE_LA_RECLAMACION
            )

    async def procesa(self, revocaciones: Sequence[RevocacionPendiente]) -> ResumenDeLaVuelta:
        """Apple, sin transacción; cada resultado, en la suya."""
        resumen = ResumenDeLaVuelta()
        for revocacion in revocaciones:
            vinculado = await vuelto_a_vincular(self._uow, revocacion)
            if vinculado is None:
                # No se sabe: se deja; al acabar el plazo vuelve a tocar
                continue
            if vinculado:
                # Vuelto a vincular: revocarlo cortaría el vínculo nuevo. Se quita sin más
                if await self._quita(revocacion):
                    resumen.omitidas += 1
                continue
            resultado = await self._intenta(revocacion)
            if resultado is True:
                if await self._quita(revocacion):
                    resumen.revocadas += 1
                continue
            if resultado is None:
                # No saldrá nunca: perdida ya, sin 20 reintentos
                intentos = await self._la_da_por_perdida(revocacion)
            else:
                intentos = await self._apunta_el_fallo(revocacion)
            resumen.fallidas += 1
            if intentos is not None and intentos >= MAXIMO_DE_INTENTOS:
                resumen.agotadas.append(revocacion.id)
                # Ya guardado: a Sentry, sin datos de nadie (el id es de la cola)
                logger.error(
                    "Apple revocation %s gave up after the last attempt; left in the queue",
                    revocacion.id,
                )
        return resumen

    async def purga_las_agotadas(self) -> int:
        """Borra las agotadas hace más de CONSERVA_LAS_AGOTADAS; cuántas."""
        async with self._uow:
            return await self._uow.apple_revocations.purga_agotadas(
                self._reloj() - CONSERVA_LAS_AGOTADAS
            )

    async def cuenta_las_agotadas(self) -> int:
        """Cuántas hay agotadas en la cola."""
        async with self._uow:
            return await self._uow.apple_revocations.cuenta_agotadas()

    async def _intenta(self, revocacion: RevocacionPendiente) -> bool | None:
        """True si Apple la revocó (un 200); False si se puede reintentar; None si no
        saldrá nunca (client id ajeno, secret que no se firma, token que ninguna clave
        configurada abre). Nunca lanza."""
        try:
            token = self._cifrado.descifra(
                revocacion.token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE
            )
            await self._apple.revoca(token, revocacion.client_id)
        except (AppleRevocacionImposibleError, SecretoIlegibleError) as error:
            logger.warning("Apple revocation impossible: %s", type(error).__name__)
            return None
        except Exception as error:
            logger.warning("Apple revocation retry failed: %s", type(error).__name__)
            return False
        return True

    async def _quita(self, revocacion: RevocacionPendiente) -> bool:
        try:
            async with self._uow:
                await self._uow.apple_revocations.delete(revocacion)
        except Exception as error:
            # Revocada en Apple: al acabar el plazo se revoca otra vez, que no hace daño
            logger.warning("Apple revocation done but not dequeued: %s", type(error).__name__)
            return False
        return True

    async def _la_da_por_perdida(self, revocacion: RevocacionPendiente) -> int | None:
        """Agotada ya; MAXIMO_DE_INTENTOS si quedó guardado, None si no."""
        try:
            async with self._uow:
                agotada = await self._uow.apple_revocations.agota(revocacion.id, self._reloj())
        except Exception as error:
            logger.warning("Apple revocation give-up not recorded: %s", type(error).__name__)
            return None
        return MAXIMO_DE_INTENTOS if agotada else None

    async def _apunta_el_fallo(self, revocacion: RevocacionPendiente) -> int | None:
        """Los intentos que lleva, ya guardados; None si no se pudo guardar."""
        try:
            async with self._uow:
                return await self._uow.apple_revocations.registra_un_fallo(
                    revocacion.id, self._reloj()
                )
        except Exception as error:
            logger.warning("Apple revocation failure not recorded: %s", type(error).__name__)
            return None
