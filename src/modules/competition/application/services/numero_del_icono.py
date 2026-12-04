"""
Lo que cambia el número del icono en las competiciones (ADR-063): el aviso silencioso
(BADGE) para quien lo ve cambiar, que se encola en la misma transacción que el cambio.

- Un partido que se abre, se anota, se valida o se cierra: sus jugadores (lo que tienen
  por anotar o validar).
- Una solicitud de inscripción que llega o se resuelve: el organizador (lo que tiene por
  aprobar).
"""

from collections.abc import Iterable

from src.modules.competition.domain.entities.match import Match
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId


def numeros_del_partido(match: Match, actor_id: UserId | None = None) -> list[AvisoPush]:
    """Un BADGE por jugador del partido; `actor_id`, quien lo cambió (si fue alguien)."""
    jugadores = {p.user_id for p in (*match.team_a_players, *match.team_b_players)}
    return [AvisoPush.numero(user_id, actor_id=actor_id) for user_id in _ordenados(jugadores)]


def numero_del_organizador(organizador_id: UserId, actor_id: UserId | None = None) -> AvisoPush:
    """El BADGE del organizador por una solicitud que llega o se resuelve."""
    return AvisoPush.numero(organizador_id, actor_id=actor_id)


def _ordenados(usuarios: Iterable[UserId]) -> list[UserId]:
    return sorted(usuarios, key=lambda u: str(u.value))
