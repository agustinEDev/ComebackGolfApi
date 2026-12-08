"""DTO del número del icono de la app (ADR-063)."""

from pydantic import BaseModel, Field


class GetMyBadgeRequestDTO(BaseModel):
    """De quién es el número."""

    user_id: str


class BadgeResponseDTO(BaseModel):
    """El número que la app pone en su icono: de 0 a 99."""

    count: int = Field(..., ge=0, le=99, description="What is waiting for you, capped at 99.")
