"""
La instantánea de lo compartido (ADR-068): lo que se veía al compartirlo, y nada más.

Sin ids ni datos de nadie que no salgan en la imagen: los nombres cortos tal como los veía
quien compartió, los puntos y el resultado. Inmutable: el enlace no caduca y enseña siempre
lo de aquel momento (en juego, con la hora).
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

# Se sube al cambiar la forma de lo que se guarda; las de antes se siguen leyendo
VERSION_DE_LA_INSTANTANEA = 1
# Las filas de una clasificación de stroke play que caben en la imagen (B5-B9)
FILAS_DE_LA_IMAGEN = 5


class EstadoDelJuego(StrEnum):
    """En juego (con la hora del momento) o terminado."""

    LIVE = "LIVE"
    FINAL = "FINAL"


class ModoDeLaTabla(StrEnum):
    """WINDOW: centrada en quien comparte; TOP: las primeras (no tiene puesto)."""

    WINDOW = "WINDOW"
    TOP = "TOP"


class TipoDeTabla(StrEnum):
    """Stableford: puntos. Medal: golpes brutos y netos."""

    STABLEFORD = "STABLEFORD"
    MEDAL = "MEDAL"


@dataclass(frozen=True)
class FilaDeLaTabla:
    """
    Una fila: sin puesto, `puesto` None; `valor`, los puntos o el neto respecto al par (por
    lo que se ordena el Medal).
    """

    puesto: int | None
    empatado: bool
    nombre: str
    valor: int | None
    golpes_brutos: int | None
    golpes_netos: int | None
    resaltada: bool
    # Los hoyos jugados mientras va en juego (sin acabar la vuelta); si no, None
    tras: int | None = None


@dataclass(frozen=True)
class TablaDeStrokePlay:
    """Hasta cinco filas de una general o de una franja, y cuántos juegan en total."""

    tipo: TipoDeTabla
    jugadores: int
    modo: ModoDeLaTabla
    filas: tuple[FilaDeLaTabla, ...]


@dataclass(frozen=True)
class MarcadorRyder:
    """La general de una Ryder: los dos equipos y sus puntos (con medios)."""

    equipo_a: str
    equipo_b: str
    puntos_a: float
    puntos_b: float


@dataclass(frozen=True)
class PartidoRyder:
    """
    Un enfrentamiento: sus jugadores y su resultado tal cual («2&1», «2UP», «AS»).
    `ganador` A, B o HALVED al terminar; en juego, quien va delante (o nadie) y `hoyos`.
    """

    formato: str
    equipo_a: str
    equipo_b: str
    jugadores_a: tuple[str, ...]
    jugadores_b: tuple[str, ...]
    resultado: str | None
    ganador: str | None
    hoyos: int | None


Contenido = TablaDeStrokePlay | MarcadorRyder | PartidoRyder


class InstantaneaInvalidaError(ValueError):
    """Una instantánea que no se puede guardar (no cabe) o leer (versión desconocida)."""


@dataclass(frozen=True)
class Instantanea:
    """Lo común a todas y su contenido. `momento`, en UTC y sin zona, como se guarda."""

    titulo: str
    subtitulo: str | None
    dia: date | None
    estado: EstadoDelJuego
    momento: datetime
    quien_comparte: str
    contenido: Contenido
