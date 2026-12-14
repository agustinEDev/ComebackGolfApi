"""El puerto de los bloqueos entre usuarios, visto desde los enlaces (ADR-066)."""

from abc import ABC, abstractmethod
from collections.abc import Collection

from src.modules.user.domain.value_objects.user_id import UserId


class IBloqueosDeLosEnlaces(ABC):
    """Si entre un usuario y otros hay un bloqueo, lo pusiera quien lo pusiera."""

    @abstractmethod
    async def hay_bloqueo(self, uno: UserId, otros: Collection[UserId]) -> bool:
        """True si entre `uno` y alguno de `otros` hay un bloqueo, en cualquier sentido."""
