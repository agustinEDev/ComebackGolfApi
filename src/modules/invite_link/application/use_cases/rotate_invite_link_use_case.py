"""Caso de Uso: el creador saca otro enlace; el de antes deja de valer (ADR-066)."""

import logging

from src.modules.invite_link.application.dto.invite_link_dto import (
    InviteLinkActionRequestDTO,
    InviteLinkResponseDTO,
)
from src.modules.invite_link.application.exceptions import (
    GroupLinkNotSupportedError,
    InviteLinkNotFoundError,
)
from src.modules.invite_link.application.ports.destinos_port import IDestinosDeLosEnlaces
from src.modules.invite_link.application.ports.invite_link_signer_port import IInviteLinkSigner
from src.modules.invite_link.application.presupuesto_de_enlaces import comprueba_el_presupuesto
from src.modules.invite_link.application.use_cases.enlace_del_creador import (
    como_dto,
    el_suyo,
    hueco_libre,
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


class RotateInviteLinkUseCase:
    """
    «Sacar otro» deja siempre un enlace nuevo y vivo: se anulan el de partida (aunque ya
    estuviera anulado: rotar uno anulado da uno nuevo) y el vivo de su destino, y se crea
    otro, en la misma transacción, con la cuenta y el destino bloqueados. Dos a la vez: la
    segunda espera a la primera y anula el que esta acaba de crear; queda uno vivo, el
    último, y cada una devuelve el suyo.

    Solo su creador, y solo si el destino existe y sigue siendo suyo; si no, 404.

    El personal de un hueco da otro personal del mismo hueco, sin tocar los demás: así el
    creador cambia uno usado por alguien que no era, después de liberarle: el hueco tiene
    que estar libre, como al pedirlo (ADR-067). Uno de grupo de una partida
    rápida (de antes) no da otro: ya no existen.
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

    async def execute(self, request: InviteLinkActionRequestDTO) -> InviteLinkResponseDTO:
        """
        Raises:
            InviteLinkNotFoundError: Si no existe, no es suyo o su destino ya no lo es
            InviteLinkLimitReachedError: Si ya creó los enlaces nuevos del día
            GroupLinkNotSupportedError: Si es uno de grupo de una partida rápida
        """
        user_id = UserId(request.user_id)
        async with self._uow:
            repo = self._uow.invite_links
            viejo = await el_suyo(repo, request.link_id, user_id)
            kind, target_id, hueco = viejo.target_kind, viejo.target_id, viejo.personal_for
        if kind is InviteTargetKind.QUICK_MATCH and hueco is None:
            raise GroupLinkNotSupportedError("Quick matches have no group link")
        ficha = await self._destinos.ficha(kind, target_id)
        if ficha is None or ficha.creator_id != user_id:
            raise InviteLinkNotFoundError("Invite link not found")
        if hueco is not None and ficha.hueco(hueco) is None:
            # Como al pedirlo: otro personal, solo para un hueco libre que se puede ocupar
            # (si no era él, el creador le libera antes); sin anular ni gastar nada
            raise InviteLinkNotFoundError("Invite link not found")
        async with self._uow:
            repo = self._uow.invite_links
            # Su cuenta lo primero, como en el borrado (ADR-059), y luego el destino: dos
            # «sacar otro» a la vez, aunque partan de enlaces distintos, van de uno en uno y
            # cada uno anula el que dejó el otro
            await bloquea_la_cuenta_activa(self._user_uow.users, user_id)
            await repo.lock_target(kind, target_id)
            # La hora, con el destino ya bloqueado (como al crearlo): el `created_at` del
            # nuevo sigue el orden de los commits y el último hereda bien la aprobación
            ahora = ahora_utc_sin_zona()
            viejo = await el_suyo(repo, request.link_id, user_id)
            vivo = await repo.find_live_for_target(kind, target_id, hueco)
            if vivo is not None:
                vivo = await repo.find_by_id_for_update(vivo.id)
            # Su hueco, libre otra vez mirado con el destino y el enlace vivo bloqueados (una
            # entrada con el vivo ya ha terminado): ocupado, 404 sin anular nada (ADR-067)
            if hueco is not None and not await hueco_libre(self._destinos, kind, target_id, hueco):
                raise InviteLinkNotFoundError("Invite link not found")
            # Antes de anular nada: sin presupuesto, el de antes sigue valiendo
            await comprueba_el_presupuesto(repo, user_id, ahora)
            for anulado in {viejo, vivo}:
                if anulado is not None and anulado.is_live:
                    anulado.revoke(ahora)
                    await repo.update(anulado)
            # Si el organizador aprueba cada entrada, el nuevo también (ADR-066)
            aprobar = (vivo or viejo).requires_approval
            nuevo = await repo.add_unless_one_is_live(
                InviteLink.create(
                    kind, target_id, user_id, ahora, requires_approval=aprobar, personal_for=hueco
                )
            )
        logger.info(
            "Invite link %s rotated to %s: %s %s by user %s",
            request.link_id,
            nuevo.id,
            kind.value,
            target_id,
            user_id.value,
        )
        return como_dto(nuevo, self._firma, self._sitio)
