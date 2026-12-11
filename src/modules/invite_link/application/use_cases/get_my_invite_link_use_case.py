"""Caso de Uso: el creador pide el enlace de su torneo o su partida rápida (ADR-066)."""

import logging

from src.modules.invite_link.application.dto.invite_link_dto import (
    GetMyInviteLinkRequestDTO,
    InviteLinkResponseDTO,
)
from src.modules.invite_link.application.exceptions import InviteLinkNotFoundError
from src.modules.invite_link.application.ports.destinos_port import IDestinosDeLosEnlaces
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.presupuesto_de_enlaces import comprueba_el_presupuesto
from src.modules.invite_link.application.use_cases.enlace_del_creador import como_dto
from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)


class GetMyInviteLinkUseCase:
    """
    Su enlace vivo, o uno nuevo si no tiene: pedirlo dos veces da el mismo (el token se
    recalcula, no se guarda). Solo el creador del destino; a cualquier otro, y si el
    destino no existe, el mismo 404. Con su cuenta (activa) bloqueada y el destino también:
    ni un borrado a la vez le deja un enlace vivo, ni dos peticiones crean dos.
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
        # La dirección principal del front (la primera de FRONTEND_URL, ADR-055)
        self._sitio = sitio
        self._user_uow = user_uow

    async def execute(self, request: GetMyInviteLinkRequestDTO) -> InviteLinkResponseDTO:
        """
        Raises:
            InviteLinkNotFoundError: Si el destino no existe o no es suyo
            InviteLinkLimitReachedError: Si no tiene uno vivo y ya creó los del día
        """
        user_id = UserId(request.user_id)
        ficha = await self._destinos.ficha(request.target_kind, request.target_id)
        if ficha is None or ficha.creator_id != user_id:
            raise InviteLinkNotFoundError("Invite link not found")
        async with self._uow:
            repo = self._uow.invite_links
            # Su cuenta, activa y bloqueada lo primero, como en el borrado (ADR-059): una
            # cuenta que se borra a la vez no se queda con un enlace vivo
            await bloquea_la_cuenta_activa(self._user_uow.users, user_id)
            await repo.lock_target(request.target_kind, request.target_id)
            link = await repo.find_live_for_target(request.target_kind, request.target_id)
            if link is None:
                ahora = ahora_utc_sin_zona()
                # Solo uno nuevo gasta del presupuesto: pedir el vivo, no
                await comprueba_el_presupuesto(repo, user_id, ahora)
                # Dos peticiones a la vez: el repositorio deja uno solo y devuelve ese
                # Si el último de ese destino pedía aprobar cada entrada, este también
                # (ADR-066), como al sacar otro
                ultimo = await repo.last_for_target(request.target_kind, request.target_id)
                aprobar = ultimo is not None and ultimo.requires_approval
                link = await repo.add_unless_one_is_live(
                    InviteLink.create(
                        request.target_kind,
                        request.target_id,
                        user_id,
                        ahora,
                        requires_approval=aprobar,
                    )
                )
                logger.info(
                    "Invite link %s created: %s %s by user %s",
                    link.id,
                    link.target_kind.value,
                    link.target_id,
                    user_id.value,
                )
        return como_dto(link, self._firma, self._sitio)
