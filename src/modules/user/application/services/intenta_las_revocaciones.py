"""
Intenta revocar al momento los refresh tokens de Apple (ADR-060), lo mejor posible.

- Lo encolado por quien desvincula Apple o borra la cuenta: ya confirmada su transacción,
  se intenta revocar; revocado, sale de la cola; si Apple falla, se apunta el fallo y queda
  para el reintento.
- El token recién canjeado de un acceso o un vínculo rechazado (correo sin verificar, otro
  Apple, cuenta desactivada...): nadie lo va a guardar, así que se encola y se intenta igual;
  si no se puede encolar, se intenta directamente.

Trabaja con su PROPIA unidad de trabajo, sobre otra sesión: un fallo aquí nunca deshace ni
caduca lo que la petición tiene cargado. Nunca lanza: lo hecho ya está hecho y la cola lo
termina. Sin Apple configurado no hace nada. Al log solo va el tipo del error, nunca el
token, el client id ni de quién era.
"""

import logging
from collections.abc import Iterable

from src.modules.user.application.ports.apple_sign_in_service_interface import (
    AppleRevocacionImposibleError,
    IAppleSignInService,
)
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
    ICifradoDeSecretos,
    SecretoIlegibleError,
)
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)


async def vuelto_a_vincular(
    uow: UserUnitOfWorkInterface, revocacion: RevocacionPendiente
) -> bool | None:
    """
    Si el `sub` de la revocación vuelve a estar vinculado a alguna cuenta (entonces no se
    revoca: cortaría la autorización del vínculo nuevo). False sin `sub` (filas de antes);
    None si no se pudo mirar.
    """
    if not revocacion.subject:
        return False
    try:
        async with uow:
            vinculo = await uow.oauth_accounts.find_by_provider_and_provider_user_id(
                OAuthProvider.APPLE, revocacion.subject
            )
    except Exception as error:
        logger.warning("Apple relink lookup failed: %s", type(error).__name__)
        return None
    return vinculo is not None


class IntentaLasRevocaciones:
    """La revocación al momento, en su propia sesión."""

    def __init__(
        self,
        uow_propia: UserUnitOfWorkInterface,
        apple: IAppleSignInService | None,
        cifrado: ICifradoDeSecretos | None,
    ):
        """
        Args:
            uow_propia: Una unidad de trabajo sobre una sesión que NO es la de la petición
                (cada paso, su transacción)
            apple: El servicio de Apple; None con Apple apagado
            cifrado: Para abrir y guardar el token; None con Apple apagado
        """
        self._uow = uow_propia
        self._apple = apple
        self._cifrado = cifrado

    async def intenta(self, revocaciones: Iterable[RevocacionPendiente | None]) -> int:
        """
        Intenta las ya encoladas (y confirmadas) por quien llama.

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

    async def revoca_el_token_fresco(self, identidad: IdentidadExterna) -> bool:
        """
        El refresh token de un acceso o un vínculo rechazado tras el canje: se encola (en
        su transacción) y se intenta. Sin token, o sin Apple, nada.

        Returns:
            Si se revocó y salió de la cola
        """
        apple, cifrado = self._apple, self._cifrado
        if apple is None or cifrado is None:
            return False
        if not identidad.refresh_token or not identidad.client_id:
            return False
        if await self._esta_vinculada(identidad):
            # Ese Apple ya está vinculado (a esta cuenta o a otra): revocar su token nuevo
            # podría cortar la autorización que usa ese vínculo (revisor L1). Se deja
            return False
        try:
            revocacion = RevocacionPendiente.encola(
                cifrado.cifra(identidad.refresh_token, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE),
                identidad.client_id,
                subject=identidad.subject,
            )
            async with self._uow:
                await self._uow.apple_revocations.save(revocacion)
        except Exception as error:
            # Sin cola (cifrado o base de datos): al menos se intenta directamente
            logger.warning("Apple revocation not queued: %s", type(error).__name__)
            return await self._revoca_sin_cola(apple, identidad.refresh_token, identidad.client_id)
        return await self._revoca(revocacion, apple, cifrado)

    async def _esta_vinculada(self, identidad: IdentidadExterna) -> bool:
        """Si ese `sub` está vinculado a alguna cuenta. Si no se puede mirar, se supone que
        sí: no revocar es lo que no rompe nada."""
        try:
            async with self._uow:
                vinculo = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
                    identidad.provider, identidad.subject
                )
        except Exception as error:
            logger.warning("Apple link lookup failed: %s", type(error).__name__)
            return True
        return vinculo is not None

    async def _revoca_sin_cola(
        self, apple: IAppleSignInService, refresh_token: str, client_id: str
    ) -> bool:
        """El último intento, sin fila que apuntar: si falla, solo queda en el log."""
        try:
            await apple.revoca(refresh_token, client_id)
        except Exception as error:
            logger.warning("Apple revocation failed, not queued: %s", type(error).__name__)
            return False
        return True

    async def _revoca(
        self,
        revocacion: RevocacionPendiente,
        apple: IAppleSignInService,
        cifrado: ICifradoDeSecretos,
    ) -> bool:
        vinculado = await vuelto_a_vincular(self._uow, revocacion)
        if vinculado is None:
            # No se sabe: se deja en la cola, sin revocar ni apuntar nada
            return False
        if vinculado:
            # Ese Apple se ha vuelto a vincular: revocar cortaría el vínculo nuevo
            return await self._quita_sin_revocar(revocacion)
        try:
            token = cifrado.descifra(
                revocacion.token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE
            )
            await apple.revoca(token, revocacion.client_id)
        except (AppleRevocacionImposibleError, SecretoIlegibleError) as error:
            # No saldrá nunca con esta configuración: perdida ya, sin 20 reintentos
            logger.warning("Apple revocation impossible: %s", type(error).__name__)
            await self._la_da_por_perdida(revocacion)
            return False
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

    async def _quita_sin_revocar(self, revocacion: RevocacionPendiente) -> bool:
        try:
            async with self._uow:
                await self._uow.apple_revocations.delete(revocacion)
        except Exception as error:
            logger.warning("Apple revocation not dequeued: %s", type(error).__name__)
            return False
        return True

    async def _la_da_por_perdida(self, revocacion: RevocacionPendiente) -> None:
        """Agotada ya, con un ERROR (a Sentry) con su id y nada más."""
        try:
            async with self._uow:
                agotada = await self._uow.apple_revocations.agota(
                    revocacion.id, ahora_utc_sin_zona()
                )
        except Exception as error:
            logger.warning("Apple revocation give-up not recorded: %s", type(error).__name__)
            return
        if agotada:
            logger.error(
                "Apple revocation %s gave up at once: it can never succeed; left in the queue",
                revocacion.id,
            )

    async def _apunta_el_fallo(self, revocacion: RevocacionPendiente) -> None:
        """Un intento más, sumado en la base de datos (no sobre lo leído)."""
        try:
            async with self._uow:
                await self._uow.apple_revocations.registra_un_fallo(
                    revocacion.id, ahora_utc_sin_zona()
                )
        except Exception as error:
            logger.warning("Apple revocation failure not recorded: %s", type(error).__name__)
