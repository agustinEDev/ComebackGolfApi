"""
Adaptador: si quien mira llega al perfil de quien compartió unas estadísticas (ADR-068).

Lo de ahora, no lo del momento de compartir: si desde entonces dejó de compartir su
actividad, o hay un bloqueo entre los dos, ya no lo abre.
"""

from uuid import UUID

from src.modules.share.application.ports.lectura_port import IPerfilesALaVista
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class PerfilesALaVistaAdapter(IPerfilesALaVista):
    """La cuenta (activa, con su actividad a la vista) y los bloqueos de quien mira."""

    def __init__(self, user_uow: UserUnitOfWorkInterface, social_uow: SocialUnitOfWorkInterface):
        self._usuarios = user_uow
        self._social = social_uow

    async def se_ve(self, quien_mira: UUID, cuenta: UUID) -> bool:
        async with self._usuarios:
            user = await self._usuarios.users.find_by_id(UserId(cuenta))
        if user is None or not user.is_active or not user.share_activity:
            return False
        # Los bloqueos de quien mira, lo pusiera quien lo pusiera
        async with self._social:
            bloqueos = await self._social.friendships.find_blocked_ids(UserId(quien_mira))
        return all(b.value != cuenta for b in bloqueos)
