"""DTOs para olvidar los avisos de huecos ocupados de una partida que se borra (ADR-067)."""

from uuid import UUID

from pydantic import BaseModel


class ForgetSlotClaimsRequestDTO(BaseModel):
    """La partida que se borra y los jugadores que entraron en ella con su enlace."""

    quick_match_id: UUID
    player_ids: list[UUID]


class ForgetSlotClaimsResponseDTO(BaseModel):
    """Cuántos avisos se olvidaron."""

    forgotten: int
