"""
Revocación Pendiente Repository Interface - Domain Layer

La cola de refresh tokens de Apple por revocar (ADR-060). Va en el Unit of Work de
usuarios: una revocación se puede encolar en la misma transacción que desvincula o
borra la cuenta, y así no se pierde si Apple falla después.
"""

import uuid
from abc import ABC, abstractmethod
from datetime import datetime

from ..entities.revocacion_pendiente import RevocacionPendiente


class RevocacionPendienteRepositoryInterface(ABC):
    """La cola de revocaciones pendientes."""

    @abstractmethod
    async def save(self, revocacion: RevocacionPendiente) -> None:
        """Encola una revocación, o guarda sus intentos."""

    @abstractmethod
    async def find_by_id(self, id: uuid.UUID) -> RevocacionPendiente | None:
        """La de ese id, si sigue en la cola."""

    @abstractmethod
    async def find_vencidas(self, ahora: datetime, limite: int) -> list[RevocacionPendiente]:
        """
        Las que toca intentar ya (sin agotar y pasada su espera), las más antiguas
        primero, como mucho `limite`, bloqueadas para esta transacción: dos reintentos a
        la vez no toman la misma.
        """

    @abstractmethod
    async def find_pendientes(self, limite: int) -> list[RevocacionPendiente]:
        """Las más antiguas primero, como mucho `limite`."""

    @abstractmethod
    async def delete(self, revocacion: RevocacionPendiente) -> None:
        """Quita de la cola una ya revocada."""
