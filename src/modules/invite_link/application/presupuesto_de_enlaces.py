"""
El presupuesto de enlaces nuevos por usuario (ADR-066): crear y sacar otro comparten 100
en 24 h. Cada uno es una fila que se queda (las inscripciones dicen por qué enlace entró
cada uno). Pedir el vivo no gasta, y anular no crea nada.
"""

from datetime import datetime, timedelta

from src.modules.invite_link.application.exceptions import InviteLinkLimitReachedError
from src.modules.invite_link.domain.repositories.invite_link_repository_interface import (
    InviteLinkRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

ENLACES_NUEVOS_AL_DIA = 100
_VENTANA = timedelta(hours=24)


async def comprueba_el_presupuesto(
    repo: InviteLinkRepositoryInterface, user_id: UserId, ahora: datetime
) -> None:
    """
    Raises:
        InviteLinkLimitReachedError: Si ya creó los que caben en las últimas 24 h

    Quien llama tiene la cuenta bloqueada: dos a la vez no cuentan los dos el mismo hueco.
    """
    if await repo.count_created_by_since(user_id, ahora - _VENTANA) >= ENLACES_NUEVOS_AL_DIA:
        raise InviteLinkLimitReachedError("Invite link limit reached")
