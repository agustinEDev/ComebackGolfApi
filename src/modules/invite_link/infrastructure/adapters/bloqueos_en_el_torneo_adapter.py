"""
Adaptador: los bloqueos con el organizador de un torneo, mirados dentro de la transacción
que aprueba en bloque las solicitudes del enlace (ADR-066).

Como `BloqueosEnLaPartidaAdapter`, no abre ni cierra la unidad de trabajo de social:
confirmarla soltaría el bloqueo del torneo a medias. Lee con la sesión de la petición.
"""

from src.modules.competition.application.ports.bloqueos_con_el_organizador_port import (
    IBloqueosConElOrganizador,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class BloqueosEnElTorneoAdapter(IBloqueosConElOrganizador):
    """Con quién tiene un bloqueo el organizador, en una consulta, sin confirmar nada."""

    def __init__(self, social_uow: SocialUnitOfWorkInterface):
        self._social_uow = social_uow

    async def bloqueados_con(self, organizador: UserId) -> set[UserId]:
        return set(await self._social_uow.friendships.find_blocked_ids(organizador))
