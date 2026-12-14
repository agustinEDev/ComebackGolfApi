"""
La cola de avisos al móvil (`push_outbox`, ADR-063).

Se escribe en la transacción abierta de lo que causa el aviso (`encola`): si eso se
deshace, el aviso también. La lee la tarea periódica de envío, que reclama filas con
`SKIP LOCKED` y un plazo, y devuelve cada una con su resultado solo si sigue siendo suya.
"""

from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from uuid import UUID

from ..entities.aviso_en_cola import AvisoEnCola
from ..value_objects.aviso_push import AvisoPush
from ..value_objects.user_id import UserId


class PushOutboxRepositoryInterface(ABC):
    """La cola, en la sesión (y la transacción) abierta."""

    @abstractmethod
    async def encola(self, avisos: Sequence[AvisoPush]) -> int:
        """
        Encola los avisos, salvo los de quien no tiene ningún token (no hay a dónde
        mandarlos) y las alertas causadas por alguien con quien hay un bloqueo. El número,
        uno por usuario mientras espera: el que llega se junta en él (y lo retiene hasta
        confirmar). Una solicitud de amistad repetida en 24 h, solo el número. Devuelve
        cuántos encoló o juntó.
        """

    @abstractmethod
    async def traslada_origenes(self, de_a: Mapping[str, str]) -> None:
        """Las alertas pendientes de un evento de Actividad pasan al que lo sustituye."""

    @abstractmethod
    async def sustituye_alertas(self, de_a: Mapping[str, AvisoPush]) -> None:
        """
        Las alertas pendientes de un evento de Actividad pasan a ser la del que lo
        sustituye con otro tipo (motivo, datos, actor, grupo y origen).
        """

    @abstractmethod
    async def reclama(
        self, ahora: datetime, hasta: datetime, limite: int
    ) -> tuple[UUID, list[AvisoEnCola]]:
        """
        Los pendientes que ya tocan y nadie tiene (`SKIP LOCKED`), marcados como de esta
        vuelta hasta `hasta`: todos los de los `limite` usuarios que más esperan, para que
        lo de un usuario salga junto. Devuelve la marca de la vuelta y los avisos.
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
