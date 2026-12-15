"""
Añadir amigos a una partida en la que ya hay jugadores con cuenta (ADR-067): en partida
rápida, un bloqueo con cualquiera de los que juegan cierra la puerta (ADR-066, B1).
"""

from collections.abc import Iterable

from src.modules.quick_match.application.exceptions import PlayersBlockedError
from src.modules.quick_match.application.ports.bloqueos_con_los_jugadores_interface import (
    IBloqueosConLosJugadores,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.user.domain.value_objects.user_id import UserId


async def exige_sin_bloqueos(
    bloqueos: IBloqueosConLosJugadores | None, partida: QuickMatch, nuevos: Iterable[UserId]
) -> None:
    """
    Con la partida bloqueada: cada uno de `nuevos` sin bloqueo (en ningún sentido) con los
    jugadores con cuenta que ya están dentro. Sin puerto (los tests de antes), no se mira.

    Raises:
        PlayersBlockedError: Si hay alguno (sin decir quién ni con quién)
    """
    if bloqueos is None:
        return
    dentro = [p.user_id for p in partida.participants if p.user_id is not None]
    for nuevo in nuevos:
        otros = [u for u in dentro if u != nuevo]
        if otros and await bloqueos.hay_bloqueo(nuevo, otros):
            raise PlayersBlockedError("Some players cannot play together.")
