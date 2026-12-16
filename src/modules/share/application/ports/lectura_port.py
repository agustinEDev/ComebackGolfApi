"""
Puertos de lectura de compartir (ADR-068): lo compartido se lee con los casos de uso del
módulo dueño, con quien comparte como quien mira, para que se apliquen sus reglas.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from src.modules.share.domain.value_objects.instantanea import (
    EstadoDelJuego,
    MarcadorRyder,
    PartidoRyder,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareScope
from src.modules.user.domain.value_objects.user_id import UserId


@dataclass(frozen=True)
class FilaLeida:
    """Una fila de una clasificación de stroke play, con su cuenta (para encontrarle)."""

    user_id: UUID | None
    puesto: int | None
    empatado: bool
    nombre: str
    valor: int | None
    golpes_brutos: int | None
    golpes_netos: int | None
    # Los hoyos que lleva (18, la vuelta entera)
    tras: int | None = None


@dataclass(frozen=True)
class TablaLeida:
    """La clasificación entera de una general o una franja, en su orden."""

    tipo: TipoDeTabla
    filas: tuple[FilaLeida, ...]


@dataclass(frozen=True)
class ClasificacionLeida:
    """
    Lo leído. `estado` None: aún no ha empezado. `player_ids`, las cuentas de los
    jugadores de un enfrentamiento, en su orden (A y luego B; None sin cuenta); las de una
    tabla salen de sus filas.
    """

    titulo: str
    subtitulo: str | None
    dia: date | None
    estado: EstadoDelJuego | None
    contenido: TablaLeida | MarcadorRyder | PartidoRyder
    player_ids: tuple[UUID | None, ...]


class ILectorDeClasificaciones(ABC):
    """Lee una clasificación como la ve quien comparte."""

    @abstractmethod
    async def lee(
        self, scope: ShareScope, target_id: UUID, quien: UserId, es_admin: bool
    ) -> ClasificacionLeida:
        """
        Raises:
            ShareTargetNotFoundError: Si no existe, no la ve, está cancelado o en borrador
            ShareNotAvailableError: Si es un partido terminado sin resultado que enseñar
        """


class IDestinosDeLosCompartidos(ABC):
    """Si lo compartido sigue existiendo, y de qué torneo es."""

    @abstractmethod
    async def competicion_de(self, scope: ShareScope, target_id: UUID) -> UUID | None:
        """El torneo del destino; None si el destino ya no existe."""
