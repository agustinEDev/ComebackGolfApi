"""
Puertos de lectura de compartir (ADR-069): lo compartido se lee con los casos de uso del
módulo dueño, con quien comparte como quien mira, para que se apliquen sus reglas.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from src.modules.share.domain.value_objects.instantanea import (
    EstadisticasDelPerfil,
    EstadoDelJuego,
    MarcadorRyder,
    PartidoRyder,
    TarjetaDelJugador,
    TipoDeTabla,
)
from src.modules.share.domain.value_objects.share_kind import ShareKind, ShareScope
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
    # Su hándicap de juego (la clasificación de una partida rápida lo enseña)
    hcp: int | None = None


@dataclass(frozen=True)
class TablaLeida:
    """La clasificación entera de una general o una franja, en su orden."""

    tipo: TipoDeTabla
    filas: tuple[FilaLeida, ...]


@dataclass(frozen=True)
class ClasificacionLeida:
    """
    Lo leído. `estado` None: aún no ha empezado. `player_ids`, las cuentas de los
    jugadores de un enfrentamiento, en su orden (A y luego B; None sin cuenta), o las de una
    tarjeta (el jugador, o los dos de la pareja); las de una tabla salen de sus filas.
    """

    titulo: str
    subtitulo: str | None
    dia: date | None
    estado: EstadoDelJuego | None
    contenido: TablaLeida | MarcadorRyder | PartidoRyder | TarjetaDelJugador | EstadisticasDelPerfil
    player_ids: tuple[UUID | None, ...]
    # Cuándo se jugó, con su zona: el día se saca en la de quien comparte (partida rápida)
    jugada_en: datetime | None = None


class ILectorDeLoCompartido(ABC):
    """Lee lo compartido (una clasificación, una tarjeta, unas estadísticas) como lo ve quien comparte."""

    @abstractmethod
    async def lee(
        self,
        scope: ShareScope,
        target_id: UUID,
        quien: UserId,
        es_admin: bool,
        *,
        kind: ShareKind,
        subject_id: UUID | None = None,
    ) -> ClasificacionLeida:
        """
        Raises:
            ShareTargetNotFoundError: Si no existe, no la ve, está cancelado o en borrador
            ShareNotAvailableError: Si es un partido terminado sin resultado que enseñar
        """


@dataclass(frozen=True)
class Destino:
    """
    Un destino que sigue existiendo, y su pantalla en la web. None en unas estadísticas: la
    suya depende de quien mira (las suyas, o el perfil de quien las compartió).
    """

    ruta: str | None


class IDestinosDeLosCompartidos(ABC):
    """Si lo compartido sigue existiendo, y qué pantalla de la web lo enseña."""

    @abstractmethod
    async def pantalla_de(self, scope: ShareScope, target_id: UUID) -> Destino | None:
        """El destino vivo; None si ya no existe."""


class IPerfilesALaVista(ABC):
    """Si quien mira llega al perfil de una cuenta desde lo que compartió (unas estadísticas)."""

    @abstractmethod
    async def se_ve(self, quien_mira: UUID, cuenta: UUID) -> bool:
        """
        La regla del perfil: sí con la cuenta activa y si su dueño no bloqueó a quien mira (si
        quien mira le bloqueó a él, o se bloquearon los dos, sí: lo ve).
        """
