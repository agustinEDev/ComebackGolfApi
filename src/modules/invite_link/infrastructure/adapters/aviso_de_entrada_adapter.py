"""Adaptador: el aviso al creador cuando alguien entra con su enlace, en social (ADR-066)."""

from datetime import datetime

from src.modules.invite_link.application.ports.aviso_de_entrada_port import (
    IAvisoDeEntradaPorEnlace,
)
from src.modules.invite_link.application.ports.destinos_port import FichaDelDestino
from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.social.application.dto.invite_link_joined_dto import (
    PublishInviteLinkJoinedRequestDTO,
)
from src.modules.social.application.use_cases.publish_invite_link_joined_use_case import (
    PublishInviteLinkJoinedUseCase,
)
from src.modules.user.domain.value_objects.user_id import UserId


class AvisoDeEntradaPorEnlaceAdapter(IAvisoDeEntradaPorEnlace):
    """Publica «Juan se ha unido con tu enlace» en la Actividad del creador."""

    def __init__(self, publica: PublishInviteLinkJoinedUseCase):
        self._publica = publica

    async def entro(
        self,
        link: InviteLink,
        ficha: FichaDelDestino,
        jugador: UserId,
        hueco: str | None = None,
        pendiente: bool = False,
        silencioso: bool = False,
        admitido_en: datetime | None = None,
    ) -> None:
        es_torneo = link.target_kind is InviteTargetKind.COMPETITION
        await self._publica.execute(
            PublishInviteLinkJoinedRequestDTO(
                creator_id=link.created_by.value,
                player_id=jugador.value,
                target_kind=link.target_kind.value,
                target_id=link.target_id,
                target_name=ficha.name if es_torneo else None,
                course_name=ficha.course_name,
                slot_name=hueco,
                pending_approval=pendiente,
                silent=silencioso,
                silent_admitted_at=admitido_en,
            )
        )
