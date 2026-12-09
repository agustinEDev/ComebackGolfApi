"""
Puertos: lo que espera al jugador fuera de Actividad, para el número del icono (ADR-063).

El número suma lo nuevo de Actividad y lo que el jugador tiene por hacer: lo de las
competiciones y las partidas rápidas en juego. Cada módulo lo cuenta con sus reglas, y
aquí solo llega el número.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.domain.value_objects.user_id import UserId


@dataclass(frozen=True)
class CompetitionPendingActions:
    """
    Cuántas cosas esperan en las competiciones y, de las contadas que tienen su aviso en
    Actividad, ese aviso por su tipo y su origen: así no cuenta dos veces (ADR-063).
    """

    total: int
    notices: frozenset[tuple[ActivityEventType, str]] = field(default_factory=frozenset)


class CompetitionPendingActionsInterface(ABC):
    """Lo que le espera en las competiciones, contado como «Requiere tu atención»."""

    @abstractmethod
    async def count(
        self, user_id: UserId, email: str | None, email_verified: bool
    ) -> CompetitionPendingActions:
        """
        Invitaciones por contestar, partidos de hoy o por validar, solicitudes por
        aprobar, sesiones sin partidos, sobres, plazas y hándicaps sin actualizar. El
        correo solo casa invitaciones si está verificado (F-07).
        """


@dataclass(frozen=True)
class QuickMatchesInPlay:
    """
    Cuántas partidas rápidas tiene en juego y cuáles: el aviso «reabierta» de una que
    sigue en juego no cuenta otra vez (decisión 6 del dueño, API #146).
    """

    total: int
    ids: frozenset[str] = field(default_factory=frozenset)

    @property
    def notices(self) -> frozenset[tuple[ActivityEventType, str]]:
        """Los avisos que ya cuentan como su partida en juego, por tipo y origen."""
        return frozenset((ActivityEventType.QUICK_MATCH_REOPENED, i) for i in self.ids)


class QuickMatchesInPlayInterface(ABC):
    """Las partidas rápidas en juego en las que participa y que no ha escondido."""

    @abstractmethod
    async def in_play(self, user_id: UserId) -> QuickMatchesInPlay:
        """Cuántas y cuáles, como la lista de la web con su filtro de IN_PROGRESS."""
