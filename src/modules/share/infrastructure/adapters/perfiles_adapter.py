"""
Adaptador: si quien mira llega al perfil de quien compartió unas estadísticas (ADR-069).

La regla del perfil, la de ahora y no la del momento de compartir: la cuenta activa (si no,
el perfil es un 404) y que su dueño no haya bloqueado a quien mira (`me_bloqueo`, F-09).
"""

from uuid import UUID

from src.modules.share.application.ports.lectura_port import IPerfilesALaVista
from src.modules.social.application.bloqueos import me_bloqueo
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class PerfilesALaVistaAdapter(IPerfilesALaVista):
    """La cuenta del dueño y la relación entre los dos."""

    def __init__(self, user_uow: UserUnitOfWorkInterface, social_uow: SocialUnitOfWorkInterface):
        self._usuarios = user_uow
        self._social = social_uow

    async def se_ve(self, quien_mira: UUID, cuenta: UUID) -> bool:
        async with self._usuarios:
            user = await self._usuarios.users.find_by_id(UserId(cuenta))
        if user is None or not user.is_active:
            return False
        async with self._social:
            return not await me_bloqueo(
                self._social.friendships, UserId(quien_mira), UserId(cuenta)
            )
