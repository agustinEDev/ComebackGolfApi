"""El puerto de los bloqueos entre quien entra en una partida y los que ya juegan (ADR-066)."""

from abc import ABC, abstractmethod
from collections.abc import Collection

from src.modules.user.domain.value_objects.user_id import UserId


class IBloqueosConLosJugadores(ABC):
    """
    Si entre un usuario y alguno de otros hay un bloqueo, lo pusiera quien lo pusiera.

    Se pregunta dentro de la transacción abierta, con la partida ya bloqueada: no la
    confirma (quien la implementa no abre ni cierra su unidad de trabajo).
    """

    @abstractmethod
    async def hay_bloqueo(self, uno: UserId, otros: Collection[UserId]) -> bool:
        """True si entre `uno` y alguno de `otros` hay un bloqueo, en cualquier sentido."""
