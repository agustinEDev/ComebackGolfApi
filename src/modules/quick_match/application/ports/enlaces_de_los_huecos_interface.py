"""El puerto hacia los enlaces personales de los huecos de una partida (ADR-067)."""

from abc import ABC, abstractmethod
from uuid import UUID


class IEnlacesDeLosHuecos(ABC):
    """
    El enlace personal de un hueco, visto desde la partida. Se usa dentro de la transacción
    abierta, con la partida bloqueada: no la confirma (quien lo implementa no abre ni cierra
    su unidad de trabajo).
    """

    @abstractmethod
    async def anula_el_del_hueco(self, quick_match_id: UUID, participant_id: UUID) -> None:
        """Anula el enlace personal vivo de ese hueco, si lo tiene (se ha quitado el hueco)."""


class _SinEnlaces(IEnlacesDeLosHuecos):
    async def anula_el_del_hueco(self, quick_match_id: UUID, participant_id: UUID) -> None:
        return None


SIN_ENLACES: IEnlacesDeLosHuecos = _SinEnlaces()
