"""In-Memory Match Repository para testing."""

from collections.abc import Callable, Collection, Sequence

from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.repositories.match_repository_interface import (
    MatchRepositoryInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.match_id import MatchId
from src.modules.competition.domain.value_objects.match_status import MatchStatus
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.user.domain.value_objects.user_id import UserId


class InMemoryMatchRepository(MatchRepositoryInterface):
    """Implementacion en memoria del repositorio de partidos para testing."""

    def __init__(
        self,
        estado_por_ronda: Callable[[RoundId], CompetitionStatus | None] | None = None,
        competicion_por_ronda: Callable[[RoundId], CompetitionId | None] | None = None,
    ):
        self._matches: dict[MatchId, Match] = {}
        # La competición de cada ronda y su estado, para el borrado de cuentas (ADR-059).
        # Sin ellos (el repositorio suelto), ningún partido sabe de qué competición es
        self._estado_por_ronda = estado_por_ronda
        self._competicion_por_ronda = competicion_por_ronda

    async def add(self, match: Match) -> None:
        self._matches[match.id] = match

    async def update(self, match: Match) -> None:
        if match.id in self._matches:
            self._matches[match.id] = match

    async def find_by_id(self, match_id: MatchId) -> Match | None:
        return self._matches.get(match_id)

    async def find_by_id_for_update(self, match_id: MatchId) -> Match | None:
        """El partido, con el bloqueo como no-op: en memoria no hay concurrencia."""
        return self._matches.get(match_id)

    async def find_completed_for_player(
        self, user_id: UserId, limit: int | None = None
    ) -> list[Match]:
        """
        Partidos terminados del jugador, del más reciente al más antiguo.

        Ordena por `created_at` del partido, mientras que la implementación
        real ordena por la fecha de la ronda: aquí no hay rondas a las que
        preguntar. Para el orden de verdad están los tests de integración.
        """
        played = [
            match
            for match in self._matches.values()
            if match.status == MatchStatus.COMPLETED
            and any(
                player.user_id == user_id
                for player in (*match.team_a_players, *match.team_b_players)
            )
        ]
        played.sort(key=lambda match: match.created_at, reverse=True)
        return played[:limit] if limit is not None else played

    async def find_by_round(self, round_id: RoundId) -> list[Match]:
        return [m for m in self._matches.values() if m.round_id == round_id]

    async def find_by_rounds(self, round_ids: Sequence[RoundId]) -> list[Match]:
        rondas = set(round_ids)
        return [m for m in self._matches.values() if m.round_id in rondas]

    async def find_by_rounds_for_player(
        self, round_ids: Sequence[RoundId], user_id: UserId
    ) -> list[Match]:
        rondas = set(round_ids)
        return [
            m
            for m in self._matches.values()
            if m.round_id in rondas and m.find_player(user_id) is not None
        ]

    async def find_unfinished_competitions_with_player(
        self, user_id: UserId
    ) -> list[CompetitionId]:
        if self._competicion_por_ronda is None or self._estado_por_ronda is None:
            return []
        acabadas = (CompetitionStatus.COMPLETED, CompetitionStatus.CANCELLED)
        competiciones: dict[CompetitionId, None] = {}
        for m in self._matches.values():
            competicion = self._competicion_por_ronda(m.round_id)
            if (
                competicion is not None
                and m.find_player(user_id) is not None
                and self._estado_por_ronda(m.round_id) not in acabadas
            ):
                competiciones[competicion] = None
        return list(competiciones)

    async def find_by_round_for_update(self, round_id: RoundId) -> list[Match]:
        # En memoria no hay nada que bloquear. Sin pasar por `find_by_round`:
        # los tests espían cuál de las dos lecturas usa cada camino
        return [m for m in self._matches.values() if m.round_id == round_id]

    async def delete(self, match_id: MatchId) -> bool:
        if match_id in self._matches:
            del self._matches[match_id]
            return True
        return False

    async def find_with_both_players(
        self, user_id: UserId, other_id: UserId, statuses: Collection[MatchStatus]
    ) -> list[Match]:
        return [
            m
            for m in self._matches.values()
            if m.status in statuses
            and m.find_player(user_id) is not None
            and m.find_player(other_id) is not None
        ]

    async def find_finished_for_players(self, user_ids: Collection[UserId]) -> list[Match]:
        buscados = set(user_ids)
        return [
            match
            for match in self._matches.values()
            if match.status.is_finished()
            and any(
                player.user_id in buscados
                for player in (*match.team_a_players, *match.team_b_players)
            )
        ]
