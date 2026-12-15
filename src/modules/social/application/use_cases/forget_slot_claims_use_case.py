"""Caso de Uso: olvidar los avisos de huecos ocupados de una partida que se borra (ADR-067)."""

from src.modules.social.application.dto.forget_slot_claims_dto import (
    ForgetSlotClaimsRequestDTO,
    ForgetSlotClaimsResponseDTO,
)
from src.modules.social.application.use_cases.publish_invite_link_joined_use_case import (
    origen_de_la_entrada,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType


class ForgetSlotClaimsUseCase:
    """
    Borra del creador los avisos «Juan ha aceptado tu invitación por WhatsApp» de una partida
    que se borra sin empezar (ADR-067): llevan de origen el de la entrada de cada jugador en
    esa partida (`origen_de_la_entrada`), no la partida, y abrirían una que ya no existe.

    Corre DENTRO de la transacción que borra la partida, sobre la misma sesión: no abre su
    unidad de trabajo ni se traga los fallos. No avisa al móvil (como el borrado de verdad).
    """

    def __init__(self, social_uow: SocialUnitOfWorkInterface):
        self._social_uow = social_uow

    async def execute(self, request: ForgetSlotClaimsRequestDTO) -> ForgetSlotClaimsResponseDTO:
        """Cuántos avisos borró, de los jugadores que entraron con su enlace."""
        repo = self._social_uow.activity_events
        borrados = 0
        for jugador in request.player_ids:
            borrados += await repo.forget_source(
                origen_de_la_entrada(str(request.quick_match_id), str(jugador)),
                [ActivityEventType.INVITE_LINK_SLOT_CLAIMED],
            )
        repo.pop_withdrawn()
        return ForgetSlotClaimsResponseDTO(forgotten=borrados)
