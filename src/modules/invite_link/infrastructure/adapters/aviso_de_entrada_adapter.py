"""
Adaptador provisional del aviso al creador cuando alguien entra con su enlace (ADR-066).

No avisa de nada: el aviso (`INVITE_LINK_JOINED` en Actividad y al móvil) llega con las
rutas de los enlaces, y hasta entonces nadie puede entrar con uno.
"""

from src.modules.invite_link.application.ports.aviso_de_entrada_port import (
    IAvisoDeEntradaPorEnlace,
)
from src.modules.invite_link.application.ports.destinos_port import FichaDelDestino
from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.user.domain.value_objects.user_id import UserId


class AvisoDeEntradaPorEnlaceAdapter(IAvisoDeEntradaPorEnlace):
    """Sin aviso: no publica ni encola nada."""

    async def entro(self, link: InviteLink, ficha: FichaDelDestino, jugador: UserId) -> None:
        return None
