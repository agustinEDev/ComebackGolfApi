"""
La cola de avisos al móvil (`push_outbox`, ADR-063).

Se escribe en la transacción abierta de lo que causa el aviso (`encola`): si eso se
deshace, el aviso también. La lee la tarea periódica de envío, que reclama filas con
`SKIP LOCKED` y un plazo, y devuelve cada una con su resultado solo si sigue siendo suya.
"""

from abc import ABC, abstractmethod
from collections.abc import Collection, Sequence
from datetime import datetime
from uuid import UUID

from ..entities.aviso_en_cola import AvisoEnCola
from ..value_objects.aviso_push import AvisoPush
from ..value_objects.user_id import UserId


class PushOutboxRepositoryInterface(ABC):
    """La cola, en la sesión (y la transacción) abierta."""

    @abstractmethod
    async def encola(self, avisos: Sequence[AvisoPush], ahora: datetime | None = None) -> int:
        """
        Encola los avisos, salvo los de quien no tiene ningún token (no hay a dónde
        mandarlos) y los causados por alguien con quien hay un bloqueo. Un número del
        icono que ya espera en la cola sin reclamar no se repite. Devuelve cuántos encoló.
        """

    @abstractmethod
    async def reclama(
        self, ahora: datetime, hasta: datetime, limite: int
    ) -> tuple[UUID, list[AvisoEnCola]]:
        """
        Los pendientes que ya tocan y nadie tiene (`SKIP LOCKED`), marcados como de esta
        vuelta hasta `hasta`. Devuelve la marca de la vuelta y los avisos.
        """

    @abstractmethod
    async def enviados_desde(
        self, grupos: Collection[tuple[UserId, str]], desde: datetime
    ) -> dict[tuple[UserId, str], datetime]:
        """Del usuario y su grupo, cuándo salió el último aviso enviado desde `desde`."""

    @abstractmethod
    async def devuelve(self, avisos: Sequence[AvisoEnCola], lease_id: UUID) -> int:
        """
        Guarda cómo quedó cada aviso (estado, intentos, cuándo toca) y lo suelta, solo si
        sigue siendo de esa vuelta. Devuelve cuántos guardó.
        """

    @abstractmethod
    async def purga(self, antes: datetime) -> int:
        """Borra los enviados y descartados que acabaron antes de `antes`. Cuántos."""
