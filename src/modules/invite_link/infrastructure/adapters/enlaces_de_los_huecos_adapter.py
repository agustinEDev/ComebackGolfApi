"""Adaptador: el enlace personal de un hueco, visto desde la partida rápida (ADR-067)."""

import logging
from uuid import UUID

from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.quick_match.application.ports.enlaces_de_los_huecos_interface import (
    IEnlacesDeLosHuecos,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class EnlacesDeLosHuecosAdapter(IEnlacesDeLosHuecos):
    """Sobre la sesión de la petición, sin confirmar: lo confirma quien quita el hueco."""

    def __init__(self, uow: InviteLinkUnitOfWorkInterface):
        self._uow = uow

    async def bloquea_el_del_hueco(self, quick_match_id: UUID, participant_id: UUID) -> None:
        repo = self._uow.invite_links
        # El destino, como pedir y sacar otro; luego la fila del enlace, como entrar
        await repo.lock_target(InviteTargetKind.QUICK_MATCH, quick_match_id)
        vivo = await repo.find_live_for_target(
            InviteTargetKind.QUICK_MATCH, quick_match_id, participant_id
        )
        if vivo is not None:
            await repo.find_by_id_for_update(vivo.id)

    async def anula_el_del_hueco(self, quick_match_id: UUID, participant_id: UUID) -> None:
        repo = self._uow.invite_links
        vivo = await repo.find_live_for_target(
            InviteTargetKind.QUICK_MATCH, quick_match_id, participant_id
        )
        if vivo is None:
            return
        vivo.revoke(ahora_utc_sin_zona())
        await repo.update(vivo)
        logging.getLogger(__name__).info(
            "Invite link %s revoked: its slot %s of quick match %s was removed",
            vivo.id,
            participant_id,
            quick_match_id,
        )
