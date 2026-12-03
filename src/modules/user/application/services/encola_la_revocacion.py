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


async def encola_la_revocacion(uow: UserUnitOfWorkInterface, vinculo: UserOAuthAccount) -> bool:
    """
    Encola el token del vínculo, si guarda uno (hoy, solo Apple).

    Returns:
        Si se encoló algo
    """
    if not vinculo.refresh_token_cifrado or not vinculo.client_id:
        return False
    await uow.apple_revocations.save(
        RevocacionPendiente.encola(vinculo.refresh_token_cifrado, vinculo.client_id)
    )
    return True
