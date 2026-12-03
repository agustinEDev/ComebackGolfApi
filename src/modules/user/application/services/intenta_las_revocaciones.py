"""
Intenta revocar al momento lo que se acaba de encolar (ADR-060).

Tras confirmar la transacción que desvincula Apple o borra la cuenta (y encola su token
en `apple_revocations_pending`), se intenta revocarlo ya: si Apple lo revoca, la fila se
quita de la cola; si no, se apunta el fallo y queda para el reintento. Nunca cambia la
respuesta de la petición: lo hecho ya está hecho, y la cola lo termina.

Sin Apple configurado no se intenta nada: la cola se queda como está. Al log solo va el
tipo del error, nunca el token, el client id ni de quién era.
"""

import logging
from collections.abc import Iterable

from src.modules.user.application.ports.apple_sign_in_service_interface import (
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

logger = logging.getLogger(__name__)


class IntentaLasRevocaciones:
    """La revocación al momento, lo mejor posible."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        apple: IAppleSignInService | None,
        cifrado: ICifradoDeSecretos | None,
    ):
        """
        Args:
            uow: Para quitar de la cola lo revocado (cada una, su transacción)
            apple: El servicio de Apple; None con Apple apagado
            cifrado: Para abrir el token guardado; None con Apple apagado
        """
        self._uow = uow
        self._apple = apple
        self._cifrado = cifrado

    async def intenta(self, revocaciones: Iterable[RevocacionPendiente | None]) -> int:
        """
        Intenta cada una, ya fuera de la transacción que las encoló.

        Returns:
            Cuántas se revocaron y salieron de la cola
        """
        pendientes = [r for r in revocaciones if r is not None]
        apple, cifrado = self._apple, self._cifrado
        if not pendientes or apple is None or cifrado is None:
            return 0
        hechas = 0
        for revocacion in pendientes:
            if await self._revoca(revocacion, apple, cifrado):
                hechas += 1
        return hechas

    async def _revoca(
        self,
        revocacion: RevocacionPendiente,
        apple: IAppleSignInService,
        cifrado: ICifradoDeSecretos,
    ) -> bool:
        try:
            token = cifrado.descifra(
                revocacion.token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE
            )
            await apple.revoca(token, revocacion.client_id)
        except Exception as error:
            logger.warning("Apple revocation failed, left queued: %s", type(error).__name__)
            await self._apunta_el_fallo(revocacion)
            return False
        try:
            async with self._uow:
                await self._uow.apple_revocations.delete(revocacion)
        except Exception as error:
            # Revocado en Apple: el reintento lo volverá a revocar, que no hace daño
            logger.warning("Apple revocation done but not dequeued: %s", type(error).__name__)
            return False
        return True

    async def _apunta_el_fallo(self, revocacion: RevocacionPendiente) -> None:
        try:
            async with self._uow:
                revocacion.anota_un_fallo()
                await self._uow.apple_revocations.save(revocacion)
        except Exception as error:
            logger.warning("Apple revocation failure not recorded: %s", type(error).__name__)
