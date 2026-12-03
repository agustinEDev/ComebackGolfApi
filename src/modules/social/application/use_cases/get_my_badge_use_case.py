"""
Caso de uso: el número del icono de la app (ADR-063).

Suma lo nuevo de Actividad (la regla del feed) y una por cada cosa que espera al
jugador, como «Requiere tu atención» de la web: lo de las competiciones, las partidas
rápidas en juego, las solicitudes de amistad (una si hay alguna, como la tarjeta) y un
hándicap que falta. Con tope de 99.

Algo pendiente cuenta UNA vez: su aviso en Actividad (una invitación por contestar, una
solicitud de amistad recibida, una plaza de la lista de espera sin ver, unos hándicaps sin
actualizar con la RFEG) no suma otra mientras el pendiente se cuente. Y cuesta un número fijo de consultas, tenga
el jugador las competiciones que tenga.
"""

from collections.abc import Callable
from datetime import datetime

from src.modules.social.application.dto.badge_dto import BadgeResponseDTO
from src.modules.social.application.feed_scope import (
    count_unseen,
    pending_requests,
    resolve_feed_scope,
)
from src.modules.social.application.ports.pending_actions_interface import (
    CompetitionPendingActionsInterface,
    QuickMatchesInPlayInterface,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

# El tope del número: el mismo que el de Actividad
BADGE_CAP = 99

# Los avisos de Actividad de lo que ya cuenta como pendiente. El contador del feed ya deja
# fuera los de invitaciones que no se pueden aceptar, así que los que quedan son de
# invitaciones por contestar: esas cuentan una vez, como invitación
YA_CUENTAN_COMO_PENDIENTES = frozenset(
    {ActivityEventType.INVITED_TO_TOURNAMENT, ActivityEventType.INVITATION_ACCEPTABLE_AGAIN}
)


class GetMyBadgeUseCase:
    """El número del icono, entre 0 y 99."""

    def __init__(
        self,
        social_uow: SocialUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        competiciones: CompetitionPendingActionsInterface,
        partidas_rapidas: QuickMatchesInPlayInterface,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._social_uow = social_uow
        self._user_uow = user_uow
        self._competiciones = competiciones
        self._partidas_rapidas = partidas_rapidas
        self._reloj = reloj

    async def execute(self, user_id_raw: str) -> BadgeResponseDTO:
        """Cuenta cada cosa una vez y se queda en 99 como mucho."""
        yo = UserId(user_id_raw)
        # Las unidades de trabajo, en serie: comparten sesión (ver resolve_feed_scope)
        async with self._user_uow:
            user = await self._user_uow.users.find_by_id(yo)
        if user is None:
            return BadgeResponseDTO(count=0)
        # Primero lo pendiente: dice qué avisos de Actividad ya cuentan como tal
        competiciones = await self._competiciones.count(
            yo, str(user.email.value) if user.email else None, user.is_email_verified()
        )
        rapidas = await self._partidas_rapidas.count_in_play(yo)

        # Las unidades de trabajo, en serie: comparten sesión (ver resolve_feed_scope)
        scope = await resolve_feed_scope(self._social_uow, self._user_uow, yo, self._reloj)
        async with self._social_uow:
            solicitudes = await pending_requests(self._social_uow.friendships, yo)
            # Lo nuevo de Actividad sin las solicitudes, las invitaciones por contestar ni
            # los avisos de las plazas y los hándicaps que se cuentan como pendientes: esos
            # cuentan una vez, como pendientes. Si el pendiente ya no está (una plaza vista,
            # un hándicap resuelto), su aviso cuenta como cualquier otro
            novedades = await count_unseen(
                self._social_uow.activity_events,
                scope,
                skip_types=YA_CUENTAN_COMO_PENDIENTES,
                skip_own_notices=competiciones.notices,
            )

        # Como la tarjeta de la web: las solicitudes de amistad son UNA fila, haya las
        # que haya
        amistad = 1 if solicitudes else 0
        # Sin hándicap, una: se lo pide el panel
        handicap = 1 if user.handicap is None else 0

        total = novedades + amistad + handicap + competiciones.total + rapidas
        return BadgeResponseDTO(count=min(total, BADGE_CAP))
