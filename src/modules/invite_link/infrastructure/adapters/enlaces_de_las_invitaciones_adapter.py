"""Adaptador: el enlace personal de una invitación, visto desde el torneo (ADR-067)."""

import logging
from uuid import UUID

from src.modules.competition.application.ports.enlaces_de_las_invitaciones_interface import (
    IEnlacesDeLasInvitaciones,
)
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

_TORNEO = InviteTargetKind.COMPETITION


class EnlacesDeLasInvitacionesAdapter(IEnlacesDeLasInvitaciones):
    """Sobre la sesión de la petición, sin confirmar: lo confirma quien retira la invitación."""

    def __init__(self, uow: InviteLinkUnitOfWorkInterface):
        self._uow = uow

    async def bloquea_el_de_la_invitacion(self, competition_id: UUID, invitation_id: UUID) -> None:
        repo = self._uow.invite_links
        # El destino, como pedir y sacar otro; luego la fila del enlace, como entrar
        await repo.lock_target(_TORNEO, competition_id)
        vivo = await repo.find_live_for_target(_TORNEO, competition_id, invitation_id)
        if vivo is not None:
            await repo.find_by_id_for_update(vivo.id)

    async def anula_el_de_la_invitacion(self, competition_id: UUID, invitation_id: UUID) -> None:
        repo = self._uow.invite_links
        vivo = await repo.find_live_for_target(_TORNEO, competition_id, invitation_id)
        if vivo is None:
            return
        vivo.revoke(ahora_utc_sin_zona())
        await repo.update(vivo)
        logging.getLogger(__name__).info(
            "Invite link %s revoked: its invitation %s of competition %s was withdrawn",
            vivo.id,
            invitation_id,
            competition_id,
        )
