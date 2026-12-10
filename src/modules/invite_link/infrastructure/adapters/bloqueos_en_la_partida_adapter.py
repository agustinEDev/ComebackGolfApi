"""
Adaptador: los bloqueos con los jugadores de una partida, mirados dentro de la transacción
de quien entra con el enlace (ADR-066, B1).

A diferencia de `BloqueosDeLosEnlacesAdapter`, no abre ni cierra la unidad de trabajo de
social: confirmarla soltaría el bloqueo de la partida a media entrada. Lee las amistades
con la sesión de la petición, dentro de la transacción abierta.
"""

from collections.abc import Collection

from src.modules.quick_match.application.ports.bloqueos_con_los_jugadores_interface import (
    IBloqueosConLosJugadores,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class BloqueosEnLaPartidaAdapter(IBloqueosConLosJugadores):
    """Con quién tiene un bloqueo `uno`, en una consulta, sin confirmar nada."""

    def __init__(self, social_uow: SocialUnitOfWorkInterface):
        self._social_uow = social_uow

    async def hay_bloqueo(self, uno: UserId, otros: Collection[UserId]) -> bool:
        bloqueados = set(await self._social_uow.friendships.find_blocked_ids(uno))
        return any(otro in bloqueados for otro in otros)
