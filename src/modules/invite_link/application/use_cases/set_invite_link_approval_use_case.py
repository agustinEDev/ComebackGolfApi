"""Caso de Uso: el organizador pide (o deja de pedir) aprobar cada entrada (ADR-066)."""

import logging
from datetime import datetime

from src.modules.invite_link.application.dto.invite_link_dto import (
    InviteLinkApprovalResponseDTO,
    SetInviteLinkApprovalRequestDTO,
)
from src.modules.invite_link.application.exceptions import (
    InviteLinkApprovalNotSupportedError,
    InviteLinkNotAvailableError,
    InviteLinkNotFoundError,
    MotivoNoDisponible,
)
from src.modules.invite_link.application.ports.aviso_de_entrada_port import (
    IAvisoDeEntradaPorEnlace,
)
from src.modules.invite_link.application.ports.destinos_port import (
    FichaDelDestino,
    IDestinosDeLosEnlaces,
)
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.use_cases.enlace_del_creador import (
    como_dto,
    el_suyo,
    lee_el_suyo,
)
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
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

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
        aviso: IAvisoDeEntradaPorEnlace,
    ):
        self._uow = uow
        # «Se ha unido» de quien entra al apagarla, ya guardado (ADR-066)
        self._aviso = aviso
        self._destinos = destinos
        self._firma = firma
        self._sitio = sitio
        self._user_uow = user_uow

    async def execute(
        self, request: SetInviteLinkApprovalRequestDTO
    ) -> InviteLinkApprovalResponseDTO:
        """
        Raises:
            InviteLinkNotFoundError: Si no existe, no es suyo o su torneo ya no lo es
            InviteLinkApprovalNotSupportedError: Al encenderla en una partida o en un público
            InviteLinkNotAvailableError: REVOKED, al encenderla en uno anulado
        """
        user_id = UserId(request.user_id)
        apagar = not request.requires_approval
        async with self._uow:
            # Solo para saber qué es: la fila se bloquea luego, tras la cuenta
            link = await lee_el_suyo(self._uow.invite_links, request.link_id, user_id)
            kind, target_id = link.target_kind, link.target_id
        if kind is not InviteTargetKind.COMPETITION:
            # Una partida nunca la pide: apagarla no cambia nada
            if not apagar:
                raise InviteLinkApprovalNotSupportedError("QUICK_MATCH")
            return self._respuesta(link, 0)
        # Como sacar otro: solo mientras el torneo sea suyo
        ficha = await self._destinos.ficha(kind, target_id)
        if ficha is None or ficha.creator_id != user_id:
            raise InviteLinkNotFoundError("Invite link not found")
        if not apagar and not ficha.approval_allowed:
            raise InviteLinkApprovalNotSupportedError("PUBLIC_TOURNAMENT")
        entraron: list[UserId] = []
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
            # Solo al pasar de encendida a apagada, las que pidieron entrar por este enlace
            # entran por orden de llegada mientras quepan. En la misma transacción y con el
            # enlace aún bloqueado (luego el torneo): quien entre ya apagada espera y no
            # adelanta a una solicitud más antigua, y volver a encenderla espera al final.
            # Si falla, no se queda a medias: se deshace todo y el error sube
            admitidos_en = ahora_utc_sin_zona()
            if estaba and apagar:
                entraron = await self._destinos.aprueba_las_solicitudes(
                    kind, target_id, user_id, link.id.value
                )
        await self._avisa_a_los_que_entraron(link, ficha, entraron, admitidos_en)
        return self._respuesta(link, len(entraron))

    async def _avisa_a_los_que_entraron(
        self,
        link: InviteLink,
        ficha: FichaDelDestino,
        entraron: list[UserId],
        admitidos_en: datetime,
    ) -> None:
        """
        Ya guardado, lo accesorio: el aviso «pide entrar» de cada uno pasa a «se ha unido»
        sin sonar (decisión del dueño, 11 dic 2026). Con el momento de la admisión: un aviso
        posterior (volvió a pedir, o entró de otra forma) no se pisa. Si falla, han entrado.
        """
        for jugador in entraron:
            try:
                await self._aviso.entro(
                    link, ficha, jugador, silencioso=True, admitido_en=admitidos_en
                )
            except Exception:
                logger.warning(
                    "Could not notify a link entry on turning approval off", exc_info=True
                )

    def _respuesta(self, link: InviteLink, entraron: int) -> InviteLinkApprovalResponseDTO:
        return InviteLinkApprovalResponseDTO(
            **como_dto(link, self._firma, self._sitio).model_dump(), approved_count=entraron
        )
