"""
Lo que cambia el número del icono en las competiciones (ADR-063): el aviso silencioso
(BADGE) para quien lo ve cambiar, que se encola en la misma transacción que el cambio.

- Un partido o una partida de franja que se abre, se anota, se valida, se entrega, se
  concede o se reparte de otra forma: sus jugadores (lo que tienen por anotar o validar).
- Una solicitud o una inscripción que llega, se resuelve o se va: el organizador (lo que
  tiene por aprobar) y quien se inscribe.
- Una ronda que se crea, cambia o se borra, sus partidos generados y sus sobres: el
  organizador (sesiones sin partidos), los capitanes (sobres por entregar) y los
  jugadores de sus partidos. Lo mismo al formar o deshacer los equipos, nombrar o
  cubrir capitanes y rehacer la agenda (sin jugadores: aún no hay partidos).
- La competición entera cambia de estado (se cancela, se termina, vuelve atrás): además,
  cada inscrito aprobado (sus partidos en juego y sus hándicaps con la RFEG).
"""

from collections.abc import Iterable

from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.domain.value_objects.round_id import RoundId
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


def jugadores_de(grupos: Iterable[Match | Partida]) -> set[UserId]:
    """Los jugadores de unos partidos (los dos bandos) o de unas partidas de franja."""
    jugadores: set[UserId] = set()
    for grupo in grupos:
        if isinstance(grupo, Partida):
            jugadores.update(grupo.user_ids)
        else:
            jugadores.update(p.user_id for p in (*grupo.team_a_players, *grupo.team_b_players))
    return jugadores


async def grupos_de_la_ronda(
    uow: CompetitionUnitOfWorkInterface, round_id: RoundId
) -> list[Match | Partida]:
    """Lo que se juega en una ronda: sus partidos (Ryder) y sus partidas de franja."""
    return [
        *await uow.matches.find_by_round(round_id),
        *await uow.partidas.de_la_franja(round_id),
    ]


def numeros_del_partido(match: Match) -> list[AvisoPush]:
    """Un BADGE por jugador del partido."""
    return numeros_de(jugadores_de([match]))


def los_que_organizan(competition: Competition) -> set[UserId]:
    """El organizador y, en una Ryder, los capitanes (sus sobres)."""
    quienes = {competition.creator_id}
    ryder = competition.ryder_cup
    if ryder is not None:
        quienes |= {c for c in (ryder.captain("A"), ryder.captain("B")) if c is not None}
    return quienes


def numeros_de_la_ronda(
    competition: Competition,
    *grupos: Iterable[Match | Partida],
    tambien: Iterable[UserId] = (),
) -> list[AvisoPush]:
    """
    Una ronda que cambia: el organizador y los capitanes, los jugadores de los partidos y
    las partidas de franja que se dan (los de antes y los de después, si cambian) y
    `tambien` (a quien la ronda le dio plaza, por ejemplo).
    """
    jugadores: set[UserId] = set(tambien)
    for grupo in grupos:
        jugadores |= jugadores_de(grupo)
    return numeros_de(los_que_organizan(competition) | jugadores)


async def numeros_de_la_competicion(
    uow: CompetitionUnitOfWorkInterface,
    competition: Competition,
    tambien: Iterable[UserId] = (),
) -> list[AvisoPush]:
    """
    La competición entera cambia de estado: los de la competición y `tambien` (los
    invitados de las invitaciones que se cierran, por ejemplo).
    """
    return numeros_de(await quienes_de_la_competicion(uow, competition) | set(tambien))


async def quienes_de_la_competicion(
    uow: CompetitionUnitOfWorkInterface, competition: Competition
) -> set[UserId]:
    """
    El organizador, los capitanes (estén o no inscritos), cada inscrito aprobado y los
    jugadores de lo que se juega: los partidos y las partidas que siguen ahí, también los
    de quien se retiró con su partida ya en juego (le cuenta mientras se juegue). Cuatro
    lecturas, dentro de la transacción de quien llama.
    """
    inscritos = await uow.enrollments.find_by_competition_and_status(
        competition.id, EnrollmentStatus.APPROVED
    )
    rondas = [r.id for r in await uow.rounds.find_by_competition(competition.id)]
    jugando = jugadores_de(
        [
            *(await uow.matches.find_by_rounds(rondas) if rondas else []),
            *await uow.partidas.de_la_competicion(competition.id),
        ]
    )
    return los_que_organizan(competition) | {e.user_id for e in inscritos} | jugando
