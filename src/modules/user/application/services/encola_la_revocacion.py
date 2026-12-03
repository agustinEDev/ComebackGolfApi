"""
Encola la revocación del refresh token de un vínculo que se quita (ADR-060).

Dentro de la transacción del que quita el vínculo: si la transacción se confirma, la
revocación queda pendiente aunque Apple falle o la API se caiga justo después; si se
deshace, no queda nada. Quien procesa la cola (o quien intenta revocar al momento) la
quita al revocarla.
"""

from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)


async def encola_la_revocacion(
    uow: UserUnitOfWorkInterface, vinculo: UserOAuthAccount
) -> list[RevocacionPendiente]:
    """
    Encola TODOS los tokens que guarda el vínculo (hoy, solo Apple: el último de cada
    cliente, la web y la app de iOS).

    Returns:
        Las revocaciones encoladas, para intentarlas tras la transacción
        (`IntentaLasRevocaciones`); vacía si el vínculo no guarda ninguno
    """
    encoladas = []
    for token_cifrado, client_id in vinculo.tokens_guardados():
        revocacion = RevocacionPendiente.encola(
            token_cifrado, client_id, subject=vinculo.provider_user_id
        )
        await uow.apple_revocations.save(revocacion)
        encoladas.append(revocacion)
    return encoladas
