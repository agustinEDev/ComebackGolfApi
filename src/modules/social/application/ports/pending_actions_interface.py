"""
Puertos: lo que espera al jugador fuera de Actividad, para el número del icono (ADR-063).

El número suma lo nuevo de Actividad y lo que el jugador tiene por hacer: lo de las
competiciones y las partidas rápidas en juego. Cada módulo lo cuenta con sus reglas, y
aquí solo llega el número.
"""

from abc import ABC, abstractmethod

from src.modules.user.domain.value_objects.user_id import UserId


class CompetitionPendingActionsInterface(ABC):
    """Lo que le espera en las competiciones, contado como «Requiere tu atención»."""

    @abstractmethod
    async def count(self, user_id: UserId, email: str | None, email_verified: bool) -> int:
        """
        Invitaciones por contestar, partidos de hoy o por validar, solicitudes por
        aprobar, sesiones sin partidos, sobres, plazas y hándicaps sin actualizar. El
        correo solo casa invitaciones si está verificado (F-07).
        """


class QuickMatchesInPlayInterface(ABC):
    """Las partidas rápidas en juego en las que participa y que no ha escondido."""

    @abstractmethod
    async def count_in_play(self, user_id: UserId) -> int:
        """Cuántas, como la lista de la web con su filtro de IN_PROGRESS."""
