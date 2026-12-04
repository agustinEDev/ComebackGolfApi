"""
Lo que cambia el número del icono en las competiciones (ADR-063): el aviso silencioso
(BADGE) para quien lo ve cambiar, que se encola en la misma transacción que el cambio.

- Un partido o una partida de franja que se abre, se anota, se valida, se entrega, se
  concede o se reparte de otra forma: sus jugadores (lo que tienen por anotar o validar).
- Una solicitud o una inscripción que llega, se resuelve o se va: el organizador (lo que
  tiene por aprobar) y quien se inscribe.
- Una ronda que se crea, cambia o se borra, sus partidos generados y sus sobres: el
  organizador (sesiones sin partidos), los capitanes (sobres por entregar) y los
  jugadores de sus partidos.
"""

from collections.abc import Iterable

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.match import Match
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId


def numeros_de(usuarios: Iterable[UserId]) -> list[AvisoPush]:
    """
    Un BADGE por usuario, sin repetir y en un orden fijo. Sin actor: solo refresca su
    número (con actor, un bloqueo lo descartaría).
    """
    return [
        AvisoPush.numero(user_id) for user_id in sorted(set(usuarios), key=lambda u: str(u.value))
    ]


def jugadores_de(partidos: Iterable[Match]) -> set[UserId]:
    """Los jugadores de unos partidos, de los dos bandos."""
    return {p.user_id for m in partidos for p in (*m.team_a_players, *m.team_b_players)}


def numeros_del_partido(match: Match) -> list[AvisoPush]:
    """Un BADGE por jugador del partido."""
    return numeros_de(jugadores_de([match]))


def numero_del_organizador(organizador_id: UserId) -> AvisoPush:
    """
    El BADGE del organizador por una solicitud que llega o se resuelve. Sin actor: solo
    refresca su número (con actor, un bloqueo lo descartaría).
    """
    return AvisoPush.numero(organizador_id)


def los_que_organizan(competition: Competition) -> set[UserId]:
    """El organizador y, en una Ryder, los capitanes (sus sobres)."""
    quienes = {competition.creator_id}
    ryder = competition.ryder_cup
    if ryder is not None:
        quienes |= {c for c in (ryder.captain("A"), ryder.captain("B")) if c is not None}
    return quienes


def numeros_de_la_ronda(competition: Competition, *partidos: Iterable[Match]) -> list[AvisoPush]:
    """
    Una ronda que cambia: el organizador y los capitanes, y los jugadores de los partidos
    que se dan (los de antes y los de después, si cambian).
    """
    jugadores: set[UserId] = set()
    for grupo in partidos:
        jugadores |= jugadores_de(grupo)
    return numeros_de(los_que_organizan(competition) | jugadores)
