"""Caso de Uso: olvidar los avisos de huecos ocupados de una partida que se borra (ADR-067)."""

from src.modules.social.application.dto.forget_slot_claims_dto import (
    ForgetSlotClaimsRequestDTO,
    ForgetSlotClaimsResponseDTO,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)


class ForgetSlotClaimsUseCase:
    """
    Borra los avisos «Juan ha aceptado tu invitación por WhatsApp» de una partida que se
    borra sin empezar (ADR-067), de todos los que entraron con su enlace aunque ya no estén:
    abrirían una partida que ya no existe.

    Corre DENTRO de la transacción que borra la partida, sobre la misma sesión: no abre su
    unidad de trabajo ni se traga los fallos. No avisa al móvil (como el borrado de verdad).
    """

    def __init__(self, social_uow: SocialUnitOfWorkInterface):
        self._social_uow = social_uow

    async def execute(self, request: ForgetSlotClaimsRequestDTO) -> ForgetSlotClaimsResponseDTO:
        """Cuántos avisos borró."""
        borrados = await self._social_uow.activity_events.forget_slot_claims_of_quick_match(
            str(request.quick_match_id)
        )
        return ForgetSlotClaimsResponseDTO(forgotten=borrados)
