"""Puerto: lo que Actividad hace cuando el creador reabre una partida rápida (ADR-065)."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from src.modules.user.domain.value_objects.user_id import UserId


@dataclass(frozen=True)
class ReopenedQuickMatch:
    """
    Una partida recién reabierta, con lo que Actividad necesita y sin entidades.

    - `players`: todos los jugadores con cuenta (también quien la tiró o está
      desactivado): de todos se retira lo que la partida publicó.
    - `notified`: a quienes se avisa (con cuenta activa, sin el creador, sin quien
      la tiró a la papelera). Los invitados no están en ninguna de las dos.
    """

    quick_match_id: str
    golf_course_id: str
    course_name: str | None
    creator_id: UserId
    creator_name: str | None
    reopened_at: datetime
    players: tuple[UserId, ...]
    notified: tuple[UserId, ...]


class QuickMatchReopeningInterface(ABC):
    """Lo que `quick_match` necesita de Actividad al reabrir, sin depender de `social`."""

    @abstractmethod
    async def reopened(self, reopened: ReopenedQuickMatch) -> None:
        """
        Retira de todos sus jugadores cómo acabó y sus logros (los logros, con su
        apunte: vuelven con su fecha y lo oculto al terminarla otra vez), publica el
        aviso «X ha reabierto la partida» a los avisados y encola los avisos al móvil.

        Corre en la transacción de quien llama: no confirma nada y PROPAGA los fallos.
        Si no puede, la partida no se reabre.
        """
