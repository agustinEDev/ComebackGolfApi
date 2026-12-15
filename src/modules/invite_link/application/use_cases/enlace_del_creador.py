"""Lo común de los casos de uso del creador: su enlace como DTO y el suyo o un 404."""

from uuid import UUID

from src.modules.invite_link.application.dto.invite_link_dto import InviteLinkResponseDTO
from src.modules.invite_link.application.exceptions import InviteLinkNotFoundError
from src.modules.invite_link.application.ports.destinos_port import IDestinosDeLosEnlaces
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.repositories.invite_link_repository_interface import (
    InviteLinkRepositoryInterface,
)
from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.value_objects.user_id import UserId


def como_dto(link: InviteLink, firma: IInviteLinkSigner, sitio: str) -> InviteLinkResponseDTO:
    """El enlace con su token y su dirección en el sitio principal (ADR-055)."""
    token = firma.sign(link.id)
    return InviteLinkResponseDTO(
        id=link.id.value,
        target_kind=link.target_kind,
        target_id=link.target_id,
        token=token,
        url=f"{sitio.rstrip('/')}/i/{token}",
        created_at=link.created_at,
        requires_approval=link.requires_approval,
        personal_for=link.personal_for,
        used_at=link.used_at,
    )


async def lee_el_suyo(
    repo: InviteLinkRepositoryInterface, link_id: UUID, user_id: UserId
) -> InviteLink:
    """
    El enlace si es de ese usuario, sin bloquear su fila: solo para leer qué es antes de
    bloquear lo que toque.

    Raises:
        InviteLinkNotFoundError: Si no existe o es de otro (el mismo 404)
    """
    link = await repo.find_by_id(InviteLinkId(link_id))
    if link is None or not link.is_created_by(user_id):
        raise InviteLinkNotFoundError("Invite link not found")
    return link


async def el_suyo(
    repo: InviteLinkRepositoryInterface, link_id: UUID, user_id: UserId
) -> InviteLink:
    """
    El enlace si es de ese usuario, con su fila bloqueada (anular, sacar otro y entrar se
    ordenan).

    Raises:
        InviteLinkNotFoundError: Si no existe o es de otro (el mismo 404)
    """
    link = await repo.find_by_id_for_update(InviteLinkId(link_id))
    if link is None or not link.is_created_by(user_id):
        raise InviteLinkNotFoundError("Invite link not found")
    return link


async def hueco_libre(
    destinos: IDestinosDeLosEnlaces, kind: InviteTargetKind, target_id: UUID, hueco: UUID
) -> bool:
    """
    Si el hueco sigue libre y se puede ocupar, leído otra vez con el destino ya bloqueado: la
    ficha de una partida se lee sin confirmar la transacción, y quitar el hueco toma el mismo
    bloqueo (ADR-067).
    """
    ficha = await destinos.ficha(kind, target_id)
    return ficha is not None and ficha.hueco(hueco) is not None
