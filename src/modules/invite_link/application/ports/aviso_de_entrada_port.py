"""El puerto del aviso al creador cuando alguien entra con su enlace (ADR-066)."""

from abc import ABC, abstractmethod

from src.modules.invite_link.application.ports.destinos_port import FichaDelDestino
from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.user.domain.value_objects.user_id import UserId


class IAvisoDeEntradaPorEnlace(ABC):
    """Actividad y el aviso al móvil del creador: «Juan se ha unido con tu enlace»."""

    @abstractmethod
    async def entro(
        self,
        link: InviteLink,
        ficha: FichaDelDestino,
        jugador: UserId,
        hueco: str | None = None,
        sin_alerta: bool = False,
    ) -> None:
        """
        Avisa al creador del enlace de que `jugador` entró en su destino; con `hueco`, que
        ocupó ese hueco reservado. `sin_alerta`: solo el número (ocupado tras terminar).
        """
