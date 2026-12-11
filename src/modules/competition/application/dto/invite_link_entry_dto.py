"""DTO de entrar en un torneo con el enlace de invitación de WhatsApp (ADR-066)."""

from datetime import date
from uuid import UUID

from pydantic import BaseModel, Field

from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada


class JoinCompetitionByLinkRequestDTO(BaseModel):
    """Quién entra, dónde y con qué enlace (ya comprobado por quien llama)."""

    competition_id: UUID
    user_id: UUID
    invite_link_id: UUID
    # El enlace pide que el organizador apruebe cada entrada (ADR-066)
    requires_approval: bool = False


class JoinCompetitionByLinkResponseDTO(BaseModel):
    """
    Si ya estaba dentro (entrar dos veces no cambia nada), y si lo que tiene es una
    solicitud por aprobar (el enlace pide aprobar cada entrada).
    """

    already_in: bool
    pending_approval: bool = False


class GetCompetitionInviteCardRequestDTO(BaseModel):
    """De qué torneo se pide lo que enseña su enlace."""

    competition_id: UUID


class CompetitionInviteCardDTO(BaseModel):
    """Lo que el enlace enseña de un torneo, también de uno privado (ADR-066)."""

    creator_id: UUID
    name: str
    start_date: date
    golf_course_id: UUID | None = Field(None, description="El primero de sus campos.")
    tournament_type: str = Field(..., description="RYDER_CUP, STABLEFORD o MEDAL.")
    free_places: int | None = Field(
        None, description="Las plazas libres; null con franjas (el cupo es de las franjas)."
    )
    state: EstadoDeLaEntrada = Field(..., description="OPEN, CLOSED o FULL.")
