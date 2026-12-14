"""
Lo común de lo que llega con el token de un enlace (ADR-066): el enlace o el 404, si quien
invita sigue activo, y el día del destino.
"""

from datetime import UTC, date
from typing import Protocol
from zoneinfo import ZoneInfo

from src.modules.invite_link.application.exceptions import InviteLinkNotFoundError
from src.modules.invite_link.application.ports.destinos_port import FichaDelDestino
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.shared.domain.value_objects.zona_por_defecto import ZONA_POR_DEFECTO


class _Cuenta(Protocol):
    """Lo que se mira de la cuenta de quien invita."""

    @property
    def is_active(self) -> bool: ...


async def el_del_token(
    uow: InviteLinkUnitOfWorkInterface, firma: IInviteLinkSigner, token: str
) -> InviteLink:
    """
    El enlace del token, vivo o anulado.

    Raises:
        InviteLinkNotFoundError: Token manipulado o de un enlace que no existe (el mismo)
    """
    link_id = firma.verify(token)
    if link_id is None:
        raise InviteLinkNotFoundError("Invite link not found")
    async with uow:
        link = await uow.invite_links.find_by_id(link_id)
    if link is None:
        raise InviteLinkNotFoundError("Invite link not found")
    return link


def invita_activo(cuenta: _Cuenta | None) -> bool:
    """
    Si quien invita tiene la cuenta activa. Desactivada (o borrada, que también queda
    inactiva): su enlace no deja entrar y no se dice su nombre. CLOSED y no REVOKED: una
    desactivada se puede reactivar y entonces vuelve a valer.
    """
    return cuenta is not None and cuenta.is_active


def dia_del_destino(ficha: FichaDelDestino, zona_de_quien_invita: ZoneInfo | None) -> date | None:
    """
    El primer día de un torneo tal cual; el de una partida, el de su hora de juego en la
    zona de quien invita (la de Madrid si no tiene).
    """
    if ficha.date is not None or ficha.played_at is None:
        return ficha.date
    zona = zona_de_quien_invita or ZONA_POR_DEFECTO
    return ficha.played_at.replace(tzinfo=UTC).astimezone(zona).date()
