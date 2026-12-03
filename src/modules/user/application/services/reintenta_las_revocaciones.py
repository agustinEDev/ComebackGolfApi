"""
El reintento de la cola de revocaciones de Apple (ADR-060), una tanda por vuelta.

Toma las que toca (sin agotar y pasada su espera), bloqueadas para esta transacción, y
las intenta una a una:
- Apple la revoca, o dice que el token ya no vale → sale de la cola.
- Falla (Apple, la red, un token que no se abre) → se apunta el fallo y la siguiente
  espera (1 min, 5 min, 30 min, 2 h y luego cada 12 h).
- Al llegar al máximo de intentos se deja de intentar: la fila se queda, con un ERROR en
  el log (llega a Sentry) con su id y sus intentos; nunca el token ni el client id.
Un fallo de una no para las demás.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from src.modules.user.application.ports.apple_sign_in_service_interface import (
    AppleTokenYaInvalidoError,
    IAppleSignInService,
)
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
    ICifradoDeSecretos,
)
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

TANDA = 25


@dataclass
class ResumenDeLaVuelta:
    """Lo que hizo una vuelta."""

    revocadas: int = 0
    fallidas: int = 0
    agotadas: list[uuid.UUID] = field(default_factory=list)


class ReintentaLasRevocaciones:
    """Una vuelta del reintento, en la transacción de su unidad de trabajo."""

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

    async def vuelta(self) -> ResumenDeLaVuelta:
        """Una tanda: las que tocan, intentadas y apuntadas en una transacción."""
        resumen = ResumenDeLaVuelta()
        ahora = self._reloj()
        async with self._uow:
            for revocacion in await self._uow.apple_revocations.find_vencidas(ahora, self._tanda):
                if await self._intenta(revocacion):
                    await self._uow.apple_revocations.delete(revocacion)
                    resumen.revocadas += 1
                    continue
                revocacion.anota_un_fallo(ahora)
                await self._uow.apple_revocations.save(revocacion)
                resumen.fallidas += 1
                if revocacion.agotada:
                    resumen.agotadas.append(revocacion.id)
        for agotada in resumen.agotadas:
            # Ya guardado: a Sentry, sin datos de nadie (el id es de la cola)
            logger.error(
                "Apple revocation %s gave up after the last attempt; left in the queue",
                agotada,
            )
        return resumen

    async def _intenta(self, revocacion: RevocacionPendiente) -> bool:
        """Si salió (revocado, o el token ya no valía). Nunca lanza."""
        try:
            token = self._cifrado.descifra(
                revocacion.token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE
            )
            await self._apple.revoca(token, revocacion.client_id)
        except AppleTokenYaInvalidoError:
            return True
        except Exception as error:
            logger.warning("Apple revocation retry failed: %s", type(error).__name__)
            return False
        return True
