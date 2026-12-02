"""
Apartar a los jugadores de un partido antes de guardarlo (1 dic 2026, ADR-059).

Los jugadores de un partido son JSONB, sin clave ajena: nada impedía guardar un partido
con alguien que borraba su cuenta a la vez. Generar y reasignar bloquean (FOR KEY SHARE)
las cuentas de sus jugadores con el repositorio de usuarios, que va en la misma sesión y
transacción que la de competiciones (las monta la composition root sobre la sesión de la
petición). El borrado de una cuenta bloquea la suya con FOR UPDATE: uno espera al otro.

Solo se empareja una cuenta activa y sin anonimizar (2 dic 2026): una desactivada por el
administrador o borrada (anonimizada) no vuelve a entrar en ningún partido, por ningún
camino (a mano, al generar, al abrir los sobres o tras el draft).
"""

import logging
from collections.abc import Iterable

from src.modules.competition.application.exceptions import PlayerNoLongerAvailableError
from src.modules.competition.domain.value_objects.match_player import MatchPlayer
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)

logger = logging.getLogger(__name__)


async def aparta_a_los_jugadores(
    users: UserRepositoryInterface, *bandos: Iterable[MatchPlayer]
) -> None:
    """
    Bloquea las cuentas de los jugadores de los bandos hasta el final de la transacción.

    Raises:
        PlayerNoLongerAvailableError: si alguna ya no existe, está desactivada o se
            anonimizó (con sus ids)
    """
    jugadores = {jugador.user_id for bando in bandos for jugador in bando}
    existen = await users.lock_for_pairing(jugadores)
    faltan = sorted(jugadores - set(existen), key=str)
    if faltan:
        # Solo los ids, en el servidor: la respuesta lleva un texto fijo
        logger.warning(
            "Pairing refused: accounts missing, deactivated or anonymized: %s",
            ", ".join(str(u) for u in faltan),
        )
        raise PlayerNoLongerAvailableError(faltan)
