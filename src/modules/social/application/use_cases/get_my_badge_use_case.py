"""
Caso de uso: el número del icono de la app (ADR-063).

Suma lo nuevo de Actividad (la regla del feed) y una por cada cosa que espera al
jugador, como «Requiere tu atención» de la web: lo de las competiciones, las partidas
rápidas en juego, las solicitudes de amistad (una si hay alguna, como la tarjeta) y un
hándicap que falta. Con tope de 99.

Algo pendiente cuenta UNA vez: su aviso en Actividad (una invitación por contestar, una
solicitud de amistad recibida, una plaza de la lista de espera sin ver, unos hándicaps sin
actualizar con la RFEG, una partida rápida reabierta que sigue en juego) no suma otra
mientras el pendiente se cuente. Y cuesta un número fijo de consultas, tenga
el jugador las competiciones que tenga.
"""

from collections.abc import Callable
from datetime import datetime

from src.modules.social.application.dto.badge_dto import BadgeResponseDTO, GetMyBadgeRequestDTO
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

    async def execute(self, request: GetMyBadgeRequestDTO) -> BadgeResponseDTO:
        """Cuenta cada cosa una vez y se queda en 99 como mucho."""
        yo = UserId(request.user_id)
        # Las unidades de trabajo, en serie: comparten sesión (ver resolve_feed_scope)
        async with self._user_uow:
            user = await self._user_uow.users.find_by_id(yo)
        if user is None:
            return BadgeResponseDTO(count=0)
        # Primero lo pendiente: dice qué avisos de Actividad ya cuentan como tal
        competiciones = await self._competiciones.count(
            yo, str(user.email.value) if user.email else None, user.is_email_verified()
        )
        rapidas = await self._partidas_rapidas.in_play(yo)

        # Las unidades de trabajo, en serie: comparten sesión (ver resolve_feed_scope)
        scope = await resolve_feed_scope(self._social_uow, self._user_uow, yo, self._reloj)
        async with self._social_uow:
            solicitudes = await pending_requests(self._social_uow.friendships, yo)
            # Lo nuevo de Actividad sin las solicitudes de amistad ni los avisos (por su tipo
            # y origen) de las invitaciones, plazas y hándicaps que se cuentan como
            # pendientes: esos cuentan una vez. Si el pendiente ya no se cuenta (una plaza
            # vista, un hándicap resuelto), su aviso cuenta como cualquier otro
            novedades = await count_unseen(
                self._social_uow.activity_events,
                scope,
                skip_own_notices=competiciones.notices | rapidas.notices,
                # «Pide entrar» (ADR-066): mientras está por aprobar cuenta su solicitud, y
                # al aprobarla o rechazarla se da por visto. Nunca cuenta por su cuenta
                skip_own_types=frozenset({ActivityEventType.INVITE_LINK_ENTRY_REQUESTED}),
            )

        # Como la tarjeta de la web: las solicitudes de amistad son UNA fila, haya las
        # que haya
        amistad = 1 if solicitudes else 0
        # Sin hándicap, o con el aviso de la ficha federativa encendido (ADR-070), una:
        # se lo pide el panel
        handicap = 1 if user.handicap_pide_atencion else 0

        total = novedades + amistad + handicap + competiciones.total + rapidas.total
        return BadgeResponseDTO(count=min(total, BADGE_CAP))
