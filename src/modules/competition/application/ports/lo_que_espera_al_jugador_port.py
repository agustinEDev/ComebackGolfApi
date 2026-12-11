"""
Puerto: lo que en las competiciones espera a un jugador, en consultas que no crecen
(ADR-063, el número del icono).

Lo pide el número del icono cada vez que la app lo necesita, y con un aviso en camino:
tiene que costar un número FIJO de consultas, tenga el jugador una competición o veinte.
Cada método es una consulta que reproduce una regla del dominio; los tests de
integración comparan cada una con el caso de uso que ya aplica esa regla, para que no se
separen.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from src.modules.competition.domain.entities.match import Match
from src.modules.competition.domain.value_objects.estado_de_tarjeta import EstadoDeTarjeta
from src.modules.competition.domain.value_objects.estado_partida import EstadoPartida
from src.modules.competition.domain.value_objects.match_id import MatchId
from src.modules.competition.domain.value_objects.partida_id import PartidaId
from src.modules.competition.domain.value_objects.round_id import RoundId
from src.modules.user.domain.value_objects.user_id import UserId


@dataclass(frozen=True)
class PistasDeLoPendiente:
    """
    Si PUEDE haber algo de lo que se calcula caro: sobres por entregar, hándicaps sin
    actualizar con la RFEG y plazas asignadas desde la lista de espera. Es más de lo que
    hay (nunca menos): con una pista, el caso de uso de siempre dice cuánto exactamente.
    Sin pista, nada que calcular, que es lo que le pasa a casi todo el mundo.
    """

    sobres: bool
    handicaps: bool
    plazas: bool


@dataclass(frozen=True)
class PartidaAbierta:
    """Una partida de stroke play del jugador, sin acabar, en una competición en juego."""

    partida_id: PartidaId
    round_id: RoundId
    estado: EstadoPartida
    mi_tarjeta: EstadoDeTarjeta
    # Si el jugador al que marca tiene hoyos apuntados por él mismo que el marcador aún no
    # ha validado (`Partida.may_mark`: el `marks_user_id` del jugador)
    hoyos_por_validar: bool


class ILoQueEsperaAlJugador(ABC):
    """Las lecturas del número del icono en las competiciones."""

    @abstractmethod
    async def invitaciones_por_contestar(
        self, user_id: UserId, email_verificado: str | None, ahora: datetime
    ) -> list[str]:
        """
        Los ids de sus invitaciones PENDING sin caducar en `ahora` (UTC sin zona, el reloj
        de `Invitation.is_expired`), por su cuenta o por su correo verificado, cada una una
        vez. Las ON_HOLD no: esperan a que se reabra la inscripción. Los ids, porque son el
        origen de su aviso en Actividad, que no cuenta otra vez.
        """

    @abstractmethod
    async def solicitudes_por_aprobar(self, user_id: UserId) -> list[tuple[str, str]]:
        """
        Las inscripciones REQUESTED de las competiciones ACTIVE que creó, como (competición,
        jugador): el número cuenta una por competición, como la tarjeta de la web, y cada
        una deja de contar su aviso de «pide entrar» (ADR-066).
        """

    @abstractmethod
    async def sesiones_sin_partidos(self, user_id: UserId) -> int:
        """
        Las sesiones de sus competiciones en juego (CLOSED o IN_PROGRESS) que se
        quedaron sin partidos (`match_generation_block`), como
        ListMySessionsWithoutMatchesUseCase.
        """

    @abstractmethod
    async def pistas(self, user_id: UserId) -> PistasDeLoPendiente:
        """Las tres pistas en una sola consulta."""

    @abstractmethod
    async def partidos_abiertos(self, user_id: UserId, desde: date, hasta: date) -> list[Match]:
        """
        Los partidos de Ryder en los que juega, de competiciones CLOSED o IN_PROGRESS: los
        IN_PROGRESS, y los SCHEDULED de rondas entre `desde` y `hasta` (el margen de las
        zonas horarias: quién abre hoy lo decide el caso de uso, con la del campo).
        """

    @abstractmethod
    async def hoyos_por_validar(self, match_ids: Sequence[MatchId]) -> set[tuple[MatchId, UserId]]:
        """
        De esos partidos, qué jugadores tienen algún hoyo que apuntaron ellos
        (`own_submitted`) y su marcador aún no ha validado (`marker_submitted`).
        """

    @abstractmethod
    async def partidas_abiertas(
        self, user_id: UserId, desde: date, hasta: date
    ) -> list[PartidaAbierta]:
        """
        Sus partidas de stroke play de competiciones CLOSED o IN_PROGRESS: las IN_PROGRESS,
        y las SCHEDULED de franjas entre `desde` y `hasta`.
        """
