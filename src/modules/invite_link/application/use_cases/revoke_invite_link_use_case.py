"""Caso de Uso: el creador anula su enlace (ADR-066)."""

import logging

from src.modules.invite_link.application.dto.invite_link_dto import InviteLinkActionRequestDTO
from src.modules.invite_link.application.use_cases.enlace_del_creador import el_suyo
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)


class RevokeInviteLinkUseCase:
    """
    Deja de valer; anular uno ya anulado no hace nada. Solo su creador; a otro, 404. Sin
    respuesta, como retirar una invitación (`CancelInvitationUseCase`): la ruta da 204.
    """

    def __init__(self, uow: InviteLinkUnitOfWorkInterface):
        self._uow = uow

    async def execute(self, request: InviteLinkActionRequestDTO) -> None:
        """
        Raises:
            InviteLinkNotFoundError: Si no existe o no es suyo
        """
        user_id = UserId(request.user_id)
        async with self._uow:
            link = await el_suyo(self._uow.invite_links, request.link_id, user_id)
            if not link.is_live:
                return
            link.revoke(ahora_utc_sin_zona())
            await self._uow.invite_links.update(link)
        logger.info(
            "Invite link %s revoked: %s %s by user %s",
            link.id,
            link.target_kind.value,
            link.target_id,
            user_id.value,
        )
