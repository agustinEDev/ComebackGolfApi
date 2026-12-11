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
from src.modules.invite_link.domain.entities.invite_link import InviteLink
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
    Encenderla, solo en el enlace vivo de un torneo privado; apagarla vale siempre, también
    en uno anulado (para aprobar lo que entró por él) y en una partida (no cambia nada).
    Solo mientras el torneo sea suyo (a otro, 404). Con su cuenta y la fila del enlace
    bloqueadas, como sacar otro: uno tras otro, y sacar otro conserva lo que haya. Al pasar
    de encendida a apagada, las solicitudes que llegaron por el enlace entran por orden de
    llegada mientras quepan (decisión del dueño).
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
            InviteLinkNotFoundError: Si no existe, no es suyo o su torneo ya no lo es
            InviteLinkApprovalNotSupportedError: Al encenderla en una partida o en un público
            InviteLinkNotAvailableError: REVOKED, al encenderla en uno anulado
        """
        user_id = UserId(request.user_id)
        apagar = not request.requires_approval
        async with self._uow:
            link = await el_suyo(self._uow.invite_links, request.link_id, user_id)
            kind, target_id = link.target_kind, link.target_id
        if kind is not InviteTargetKind.COMPETITION:
            # Una partida nunca la pide: apagarla no cambia nada
            if not apagar:
                raise InviteLinkApprovalNotSupportedError("QUICK_MATCH")
            return como_dto(link, self._firma, self._sitio)
        # Como sacar otro: solo mientras el torneo sea suyo
        ficha = await self._destinos.ficha(kind, target_id)
        if ficha is None or ficha.creator_id != user_id:
            raise InviteLinkNotFoundError("Invite link not found")
        if not apagar and not ficha.approval_allowed:
            raise InviteLinkApprovalNotSupportedError("PUBLIC_TOURNAMENT")
        async with self._uow:
            # Su cuenta primero (ADR-059), y luego la fila del enlace, como al sacar otro
            await bloquea_la_cuenta_activa(self._user_uow.users, user_id)
            link = await el_suyo(self._uow.invite_links, request.link_id, user_id)
            # Anulado ya no deja entrar: encenderla no tiene sentido; apagarla sí, para
            # aprobar las que entraron por él
            if not link.is_live and not apagar:
                raise InviteLinkNotAvailableError(MotivoNoDisponible.REVOKED)
            estaba = link.requires_approval
            link.set_requires_approval(request.requires_approval)
            await self._uow.invite_links.update(link)
        logger.info(
            "Invite link %s approval set to %s by user %s",
            link.id,
            request.requires_approval,
            user_id.value,
        )
        # Solo al pasar de encendida a apagada, ya guardado: las que pidieron entrar por el
        # enlace (por este, si está anulado) entran por orden de llegada mientras quepan
        if estaba and apagar:
            await self._aprueba_las_solicitudes(link, user_id)
        return como_dto(link, self._firma, self._sitio)

    async def _aprueba_las_solicitudes(self, link: InviteLink, user_id: UserId) -> None:
        """
        Lo accesorio, ya guardado el cambio: si falla de forma imprevista, la aprobación
        queda apagada igual (no un 500) y las solicitudes siguen pendientes, a mano.
        """
        try:
            await self._destinos.aprueba_las_solicitudes(
                link.target_kind,
                link.target_id,
                user_id,
                None if link.is_live else link.id.value,
            )
        except Exception:
            logger.warning("Could not approve the link requests", exc_info=True)
