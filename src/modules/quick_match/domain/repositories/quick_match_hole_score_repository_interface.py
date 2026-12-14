"""
QuickMatchHoleScore Repository Interface - Domain Layer.
"""

from abc import ABC, abstractmethod

from ..entities.quick_match_hole_score import QuickMatchHoleScore
from ..value_objects.participant_id import ParticipantId
from ..value_objects.quick_match_hole_score_id import QuickMatchHoleScoreId
from ..value_objects.quick_match_id import QuickMatchId


class QuickMatchHoleScoreRepositoryInterface(ABC):
    """Interfaz para el repositorio de scores por hoyo de una partida rapida."""

    @abstractmethod
    async def add(self, hole_score: QuickMatchHoleScore) -> None:
        pass

    @abstractmethod
    async def update(self, hole_score: QuickMatchHoleScore) -> None:
        pass

    @abstractmethod
    async def find_by_id(self, hole_score_id: QuickMatchHoleScoreId) -> QuickMatchHoleScore | None:
        pass

    @abstractmethod
    async def find_by_match_hole_and_participant(
        self, quick_match_id: QuickMatchId, hole_number: int, participant_id: ParticipantId
    ) -> QuickMatchHoleScore | None:
        """Busca el score de un participante en un hoyo concreto (para upsert)."""
        pass

    @abstractmethod
    async def find_by_match(self, quick_match_id: QuickMatchId) -> list[QuickMatchHoleScore]:
        """Lista todos los scores registrados de una partida, ordenados por hoyo."""
        pass

    @abstractmethod
    async def find_by_matches(
        self, quick_match_ids: list[QuickMatchId]
    ) -> list[QuickMatchHoleScore]:
        """Los scores de varias partidas en una sola lectura, no una por partida."""
        pass

    @abstractmethod
    async def last_scored_hole(self, quick_match_id: QuickMatchId) -> int:
        """El último hoyo con algún golpe en esa partida, de cualquiera; 0 sin golpes (ADR-066)."""
        pass

    @abstractmethod
    async def reassign_participant(
        self, quick_match_id: QuickMatchId, from_id: ParticipantId, to_id: ParticipantId
    ) -> None:
        """
        Pasa todos los golpes de un participante a otro en esa partida, en una sola
        escritura: el hueco reservado que ocupa una cuenta, o al revés al liberarlo
        (ADR-066). Quién los apuntó no cambia.
        """
        pass

    @abstractmethod
    async def played_holes(
        self, quick_match_ids: list[QuickMatchId]
    ) -> dict[tuple[QuickMatchId, ParticipantId], int]:
        """
        Cuantos hoyos tiene anotados cada participante en esas partidas (la
        raya tambien: tener fila es haber jugado el hoyo). En una sola lectura.
        """
        pass
