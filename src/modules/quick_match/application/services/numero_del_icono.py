"""
Lo que cambia el número del icono en las partidas rápidas (ADR-063): una partida que
empieza o se cancela cambia las «en juego» de cada jugador con cuenta. El aviso
silencioso (BADGE) se encola en la misma transacción que el cambio.
"""

from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId


def numeros_de_la_partida(
    quick_match: QuickMatch, actor_id: UserId | None = None
) -> list[AvisoPush]:
    """Un BADGE por jugador con cuenta (los invitados no tienen móvil al que avisar)."""
    con_cuenta = {p.user_id for p in quick_match.participants if p.user_id is not None}
    return [
        AvisoPush.numero(user_id, actor_id=actor_id)
        for user_id in sorted(con_cuenta, key=lambda u: str(u.value))
    ]
