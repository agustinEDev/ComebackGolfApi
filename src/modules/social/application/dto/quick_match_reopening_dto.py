"""DTO de lo que hace Actividad al reabrir una partida rápida (API #146, ADR-065)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class ReopenQuickMatchActivityRequestDTO(BaseModel):
    """
    La partida reabierta: de quién retirar lo publicado (`players`, todos con cuenta) y
    a quién avisar (`notified`).
    """

    quick_match_id: str
    golf_course_id: str
    course_name: str | None = None
    creator_id: UUID
    creator_name: str | None = None
    reopened_at: datetime
    players: list[UUID] = Field(default_factory=list)
    notified: list[UUID] = Field(default_factory=list)


class ReopenQuickMatchActivityResponseDTO(BaseModel):
    """Cuánto se retiró y cuántos avisos «reabierta» entraron."""

    withdrawn: int
    notices: int
