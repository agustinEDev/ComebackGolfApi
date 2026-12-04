"""
Puerto: las aperturas de la anotación ya avisadas al móvil (ADR-063).

La anotación se abre sola a su hora (6:00, 12:00 o 18:00 en la zona del campo, o la
primera salida de una franja de stroke play) sin que nada se escriba: el número del
icono sube sin causa. La tarea de las aperturas avisa en silencio a sus jugadores, una
vez por apertura: lo apunta aquí, en la misma transacción que encola los avisos.
"""

from abc import ABC, abstractmethod
from datetime import date, datetime

from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.value_objects.round_id import RoundId


class IAperturasAvisadas(ABC):
    """Las rondas que pueden abrir y la marca de cada apertura avisada."""

    @abstractmethod
    async def rondas_entre(self, desde: date, hasta: date) -> list[Round]:
        """
        Las rondas programadas o en juego de esas fechas, de competiciones que se
        juegan: las que pueden abrir su anotación.
        """

    @abstractmethod
    async def marca(self, round_id: RoundId, abre: datetime, ahora: datetime) -> bool:
        """
        Apunta que la apertura de esa ronda a esa hora (UTC, sin zona) está avisada.
        True si la apuntó esta llamada; False si ya lo estaba (otro proceso, otra vuelta):
        entonces no se avisa otra vez. Si la ronda cambia de hora, la nueva es otra apertura.
        """

    @abstractmethod
    async def purga(self, antes: datetime) -> int:
        """Borra las marcas de aperturas anteriores a `antes`. Cuántas."""
