"""El repositorio de los compartidos (ADR-068)."""

from abc import ABC, abstractmethod
from datetime import datetime

from src.modules.share.domain.entities.share import Share
from src.modules.user.domain.value_objects.user_id import UserId


class ShareRepositoryInterface(ABC):
    """Se buscan por su huella; nunca por el enlace en claro."""

    @abstractmethod
    async def add(self, share: Share) -> None:
        """Guarda uno nuevo."""

    @abstractmethod
    async def update(self, share: Share) -> None:
        """Guarda los cambios de uno (vaciarlo al irse su destino)."""

    @abstractmethod
    async def find_by_huella(self, huella: str) -> Share | None:
        """El de esa huella, o nada."""

    @abstractmethod
    async def count_created_by_since(self, user_id: UserId, desde: datetime) -> int:
        """Cuántos ha creado esa cuenta desde ese instante (el presupuesto)."""
