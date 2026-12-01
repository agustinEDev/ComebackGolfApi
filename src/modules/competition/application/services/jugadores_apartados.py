"""
Apartar a los jugadores de un partido antes de guardarlo (1 dic 2026, ADR-059).

Los jugadores de un partido son JSONB, sin clave ajena: nada impedía guardar un partido
con alguien que borraba su cuenta a la vez. Generar y reasignar bloquean (FOR KEY SHARE)
a sus jugadores en su transacción, y el borrado de una cuenta bloquea la suya con FOR
UPDATE: uno espera al otro. Si al bloquearlos alguno ya no está (borrado o desactivado),
el emparejamiento no se guarda.
"""

from collections.abc import Iterable

from src.modules.competition.application.exceptions import PlayerNoLongerAvailableError
from src.modules.competition.domain.repositories.match_repository_interface import (
    MatchRepositoryInterface,
)
from src.modules.competition.domain.value_objects.match_player import MatchPlayer


async def aparta_a_los_jugadores(
    matches: MatchRepositoryInterface, *bandos: Iterable[MatchPlayer]
) -> None:
    """
    Bloquea a los jugadores de los bandos hasta el final de la transacción.

    Raises:
        PlayerNoLongerAvailableError: si alguno ya no existe o está desactivado
    """
    jugadores = {jugador.user_id for bando in bandos for jugador in bando}
    siguen = await matches.lock_active_players(jugadores)
    if jugadores - set(siguen):
        raise PlayerNoLongerAvailableError(
            "A player of this pairing is no longer available; generate the pairing again."
        )
