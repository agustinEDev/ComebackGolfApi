"""
La instantánea de lo compartido (ADR-069): lo que se veía al compartirlo, y nada más.

Sin ids ni datos de nadie que no salgan en la imagen: los nombres cortos tal como los veía
quien compartió, los puntos y el resultado. Inmutable: el enlace no caduca y enseña siempre
lo de aquel momento (en juego, con la hora).
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from src.shared.domain.services.countable_round import HALF_ROUND_HOLES
from src.shared.domain.services.stroke_play_scoring import StrokePlayScoring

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
    # El hándicap de juego (la clasificación de una partida rápida lo enseña)
    hcp: int | None = None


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


@dataclass(frozen=True)
class HoyoDeLaTarjeta:
    """
    Un hoyo de la tarjeta: sin jugar, `golpes` None y `raya` falso; con raya (recogió),
    `golpes` None y `raya` cierto. `puntos`, los Stableford (None sin jugar).
    """

    numero: int
    par: int
    golpes: int | None
    raya: bool
    recibidos: int
    puntos: int | None

    @classmethod
    def de(
        cls, numero: int, par: int, golpes: int | None, raya: bool, recibidos: int
    ) -> "HoyoDeLaTarjeta":
        """Un hoyo con sus puntos Stableford: la raya, cero; sin jugar, None."""
        puntos = None
        if raya:
            puntos = 0
        elif golpes is not None:
            puntos = StrokePlayScoring.hole_points(golpes, par, recibidos)
        return cls(numero, par, None if raya else golpes, raya, recibidos, puntos)

    @property
    def jugado(self) -> bool:
        return self.golpes is not None or self.raya

    @property
    def bruto(self) -> int | None:
        """Los golpes; la raya vale su doble bogey neto (par + 2 + recibidos, WHS)."""
        if self.raya:
            return StrokePlayScoring.net_double_bogey(self.par, self.recibidos)
        return self.golpes


@dataclass(frozen=True)
class TarjetaDelJugador:
    """
    La tarjeta de un jugador (o de la pareja de un foursomes, dos nombres y sin puntos: no
    es vuelta propia), hoyo a hoyo, con los golpes que recibe en cada uno. Sin su hándicap
    de juego: lo que dice la imagen son los golpes recibidos (B11 del Kind).
    """

    nombres: tuple[str, ...]
    con_puntos: bool
    hoyos: tuple[HoyoDeLaTarjeta, ...]

    @property
    def nombre(self) -> str:
        return " / ".join(self.nombres)

    @property
    def jugados(self) -> int:
        return sum(1 for h in self.hoyos if h.jugado)

    @property
    def bruto(self) -> int:
        return sum(h.bruto or 0 for h in self.hoyos if h.jugado)

    @property
    def golpes_recibidos(self) -> int:
        """
        Los que recibe en lo jugado, como el neto (bruto - recibidos): la suma de los de
        cada hoyo jugado (en match play, sobre la diferencia; en foursomes, los de la
        pareja). Negativo, los que da un «plus» (Agustín, 17 dic 2026).
        """
        return sum(h.recibidos for h in self.hoyos if h.jugado)

    @property
    def neto(self) -> int:
        """Los golpes netos de lo jugado (una raya, par + 2)."""
        return sum((h.bruto or 0) - h.recibidos for h in self.hoyos if h.jugado)

    @property
    def neto_al_par(self) -> int:
        return self.neto - sum(h.par for h in self.hoyos if h.jugado)

    @property
    def puntos(self) -> int | None:
        if not self.con_puntos:
            return None
        return sum(h.puntos or 0 for h in self.hoyos if h.jugado)

    @property
    def par(self) -> int:
        """El par de la tarjeta (el de su barra)."""
        return sum(h.par for h in self.hoyos)

    @property
    def ultimo_jugado(self) -> int:
        """El número del último hoyo jugado («tras el 13»), no cuántos lleva."""
        return max((h.numero for h in self.hoyos if h.jugado), default=0)

    @property
    def con_ida(self) -> bool:
        return any(h.jugado for h in self.hoyos if h.numero <= HALF_ROUND_HOLES)

    @property
    def con_vuelta(self) -> bool:
        return any(h.jugado for h in self.hoyos if h.numero > HALF_ROUND_HOLES)


@dataclass(frozen=True)
class EstadisticasDelPerfil:
    """
    Las de quien comparte: su hándicap y su tendencia (negativa es mejorar), su mejor
    vuelta (golpes de la mejor de 18 hoyos), sus birdies o mejor y sus vueltas.
    """

    handicap: float | None
    tendencia: float | None
    mejor_vuelta: int | None
    birdies: int
    vueltas: int
    # Si las vueltas llegan al tope que miran las estadísticas: la imagen dice «100+»
    vueltas_con_tope: bool = False


Contenido = (
    TablaDeStrokePlay | MarcadorRyder | PartidoRyder | TarjetaDelJugador | EstadisticasDelPerfil
)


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
