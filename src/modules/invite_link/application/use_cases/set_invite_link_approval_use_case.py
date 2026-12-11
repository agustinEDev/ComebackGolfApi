"""Caso de Uso: el organizador pide (o deja de pedir) aprobar cada entrada (ADR-066)."""

import logging

from src.modules.invite_link.application.dto.invite_link_dto import (
    InviteLinkResponseDTO,
    SetInviteLinkApprovalRequestDTO,
)
from src.modules.invite_link.application.exceptions import (
    InviteLinkApprovalNotSupportedError,
    InviteLinkNotAvailableError,
    MotivoNoDisponible,
)
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.use_cases.enlace_del_creador import como_dto, el_suyo
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class SetInviteLinkApprovalUseCase:
    """
    Solo en el enlace vivo de un torneo, y solo su creador (a otro, 404). Con la fila del
    enlace bloqueada, como anular y sacar otro: uno tras otro, y sacar otro conserva lo que
    haya. Apagarla no aprueba las solicitudes ya hechas: las decide el organizador.
    """

    def __init__(self, uow: InviteLinkUnitOfWorkInterface, firma: IInviteLinkSigner, sitio: str):
        self._uow = uow
        self._firma = firma
        self._sitio = sitio

    async def execute(self, request: SetInviteLinkApprovalRequestDTO) -> InviteLinkResponseDTO:
        """
        Raises:
            InviteLinkNotFoundError: Si no existe o no es suyo
            InviteLinkApprovalNotSupportedError: Si es el de una partida rápida
            InviteLinkNotAvailableError: REVOKED, si ya está anulado
        """
        user_id = UserId(request.user_id)
        async with self._uow:
            link = await el_suyo(self._uow.invite_links, request.link_id, user_id)
            if link.target_kind is not InviteTargetKind.COMPETITION:
                raise InviteLinkApprovalNotSupportedError("Only tournaments approve entries")
            if not link.is_live:
                raise InviteLinkNotAvailableError(MotivoNoDisponible.REVOKED)
            link.set_requires_approval(request.requires_approval)
            await self._uow.invite_links.update(link)
        logger.info(
            "Invite link %s approval set to %s by user %s",
            link.id,
            request.requires_approval,
            user_id.value,
        )
        return como_dto(link, self._firma, self._sitio)
