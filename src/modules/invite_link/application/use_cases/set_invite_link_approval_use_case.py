"""Caso de Uso: el organizador pide (o deja de pedir) aprobar cada entrada (ADR-066)."""

import logging

from src.modules.invite_link.application.dto.invite_link_dto import (
    InviteLinkResponseDTO,
    SetInviteLinkApprovalRequestDTO,
)
from src.modules.invite_link.application.exceptions import (
    InviteLinkApprovalNotSupportedError,
    InviteLinkNotAvailableError,
    InviteLinkNotFoundError,
    MotivoNoDisponible,
)
from src.modules.invite_link.application.ports.destinos_port import IDestinosDeLosEnlaces
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.use_cases.enlace_del_creador import como_dto, el_suyo
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class SetInviteLinkApprovalUseCase:
    """
    Solo en el enlace vivo de un torneo privado, y solo mientras sea suyo (a otro, 404);
    apagarla vale siempre. Con su cuenta y la fila del enlace bloqueadas, como sacar otro:
    uno tras otro, y sacar otro conserva lo que haya. Al apagarla, las solicitudes que
    llegaron por el enlace entran por orden de llegada mientras quepan (decisión del dueño).
    """

    def __init__(
        self,
        uow: InviteLinkUnitOfWorkInterface,
        destinos: IDestinosDeLosEnlaces,
        firma: IInviteLinkSigner,
        sitio: str,
        user_uow: UserUnitOfWorkInterface,
    ):
        self._uow = uow
        self._destinos = destinos
        self._firma = firma
        self._sitio = sitio
        self._user_uow = user_uow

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
            kind, target_id = link.target_kind, link.target_id
        if kind is not InviteTargetKind.COMPETITION:
            raise InviteLinkApprovalNotSupportedError("QUICK_MATCH")
        # Como sacar otro: solo mientras el torneo sea suyo
        ficha = await self._destinos.ficha(kind, target_id)
        if ficha is None or ficha.creator_id != user_id:
            raise InviteLinkNotFoundError("Invite link not found")
        if request.requires_approval and not ficha.approval_allowed:
            raise InviteLinkApprovalNotSupportedError("PUBLIC_TOURNAMENT")
        async with self._uow:
            # Su cuenta primero (ADR-059), y luego la fila del enlace, como al sacar otro
            await bloquea_la_cuenta_activa(self._user_uow.users, user_id)
            link = await el_suyo(self._uow.invite_links, request.link_id, user_id)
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
        if not request.requires_approval:
            # Ya guardado: las que pidieron entrar por el enlace entran por orden de llegada
            # mientras quepan (decisión del dueño)
            await self._destinos.aprueba_las_solicitudes(kind, target_id, user_id)
        return como_dto(link, self._firma, self._sitio)
