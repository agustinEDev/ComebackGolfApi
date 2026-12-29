"""In-Memory Round Repository para testing."""

from datetime import date

from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.repositories.round_repository_interface import (
    RoundRepositoryInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.round_id import RoundId


class InMemoryRoundRepository(RoundRepositoryInterface):
    """Implementacion en memoria del repositorio de rondas para testing."""

    def __init__(self):
        self._rounds: dict[RoundId, Round] = {}

    def competicion_de(self, round_id: RoundId) -> CompetitionId | None:
        """La competición de una ronda guardada, o None (la lee el repo de partidos)."""
        ronda = self._rounds.get(round_id)
        return ronda.competition_id if ronda is not None else None

    def fecha_de(self, round_id: RoundId) -> date | None:
        """La jornada de una ronda guardada, o None (la lee el repo de partidas)."""
        ronda = self._rounds.get(round_id)
        return ronda.round_date if ronda is not None else None

    async def add(self, round: Round) -> None:
        self._rounds[round.id] = round

    async def update(self, round: Round) -> None:
        if round.id in self._rounds:
            self._rounds[round.id] = round

    async def find_by_id(self, round_id: RoundId) -> Round | None:
        return self._rounds.get(round_id)

    async def find_by_id_for_update(self, round_id: RoundId) -> Round | None:
        # En memoria no hay nada que bloquear ni nada viejo que refrescar
        return self._rounds.get(round_id)

    async def find_by_id_fresh(self, round_id: RoundId) -> Round | None:
        # En memoria no hay copia vieja que refrescar
        return self._rounds.get(round_id)

    async def find_by_competition(self, competition_id: CompetitionId) -> list[Round]:
        return [r for r in self._rounds.values() if r.competition_id == competition_id]

    async def find_by_competition_and_date(
        self, competition_id: CompetitionId, round_date: date
    ) -> list[Round]:
        return [
            r
            for r in self._rounds.values()
            if r.competition_id == competition_id and r.round_date == round_date
        ]

    async def delete(self, round_id: RoundId) -> bool:
        if round_id in self._rounds:
            del self._rounds[round_id]
            return True
        return False

    async def find_by_ids(self, round_ids: list[RoundId]) -> list[Round]:
        return [self._rounds[i] for i in dict.fromkeys(round_ids) if i in self._rounds]
