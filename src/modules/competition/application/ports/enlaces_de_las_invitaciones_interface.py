"""El puerto hacia los enlaces personales de las invitaciones de un torneo (ADR-067)."""

from abc import ABC, abstractmethod
from uuid import UUID


class IEnlacesDeLasInvitaciones(ABC):
    """
    El enlace personal de una invitación, visto desde el torneo. Se usa dentro de la
    transacción abierta: no la confirma (quien lo implementa no abre ni cierra su unidad de
    trabajo).
    """

    @abstractmethod
    async def bloquea_el_de_la_invitacion(self, competition_id: UUID, invitation_id: UUID) -> None:
        """
        Bloquea, antes que el torneo, el destino del enlace y el enlace personal vivo de esa
        invitación: el mismo orden que pedirlo (el destino) y que entrar con él (primero el
        enlace, luego el torneo), sin interbloqueos (ADR-067).
        """

    @abstractmethod
    async def anula_el_de_la_invitacion(self, competition_id: UUID, invitation_id: UUID) -> None:
        """Anula el enlace personal vivo de esa invitación, si lo tiene (se ha retirado)."""


class _SinEnlaces(IEnlacesDeLasInvitaciones):
    async def bloquea_el_de_la_invitacion(self, competition_id: UUID, invitation_id: UUID) -> None:
        return None

    async def anula_el_de_la_invitacion(self, competition_id: UUID, invitation_id: UUID) -> None:
        return None


SIN_ENLACES: IEnlacesDeLasInvitaciones = _SinEnlaces()
