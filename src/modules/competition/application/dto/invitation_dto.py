"""DTOs para el modulo de invitaciones."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class SendInvitationByUserIdRequestDTO(BaseModel):
    """DTO para enviar invitacion por user_id."""

    competition_id: UUID
    inviter_id: UUID
    invitee_user_id: UUID
    personal_message: str | None = Field(None, max_length=500)


class SendInvitationByEmailRequestDTO(BaseModel):
    """DTO para enviar invitacion por email."""

    competition_id: UUID
    inviter_id: UUID
    invitee_email: str
    personal_message: str | None = Field(None, max_length=500)


class SendPersonalInvitationRequestDTO(BaseModel):
    """
    Invitar por WhatsApp (ADR-067): solo el nombre; viaja como enlace personal, sin correo.
    """

    competition_id: UUID
    inviter_id: UUID
    invitee_name: str = Field(..., min_length=1, max_length=100)
    personal_message: str | None = Field(None, max_length=500)


class ClaimPersonalInvitationRequestDTO(BaseModel):
    """Quién entra con el enlace personal de una invitación, ya comprobado (ADR-067)."""

    competition_id: UUID
    invitation_id: UUID
    user_id: UUID
    # El enlace por el que entra: se recuerda en su inscripción
    invite_link_id: UUID | None = None


class ClaimPersonalInvitationResponseDTO(BaseModel):
    """Si ya la había aceptado (entrar dos veces no cambia nada) y el nombre que llevaba."""

    already_in: bool
    invitee_name: str | None = None


class RespondInvitationRequestDTO(BaseModel):
    """DTO para responder a una invitacion."""

    invitation_id: UUID
    user_id: UUID
    action: str  # "ACCEPT" or "DECLINE"


class InvitationResponseDTO(BaseModel):
    """DTO de respuesta con shape completa del contrato frontend."""

    id: UUID
    competition_id: UUID
    competition_name: str
    inviter_id: UUID
    inviter_name: str
    # Sin el correo de quien se eligió por id, y sin la cuenta de un correo tecleado
    # mientras no responda (auditoría de la fase 6, B-01/B-03)
    invitee_email: str | None = None
    invitee_user_id: UUID | None = None
    invitee_name: str | None = None
    status: str
    personal_message: str | None = None
    expires_at: datetime
    responded_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class RespondInvitationResponseDTO(BaseModel):
    """DTO de respuesta al responder a una invitacion."""

    id: UUID
    competition_id: UUID
    competition_name: str
    inviter_id: UUID
    inviter_name: str
    # Nulo en una personal (ADR-067)
    invitee_email: str | None = None
    invitee_user_id: UUID | None = None
    invitee_name: str | None = None
    status: str
    personal_message: str | None = None
    expires_at: datetime
    responded_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    enrollment_id: UUID | None = None


class PaginatedInvitationResponseDTO(BaseModel):
    """DTO paginado de invitaciones."""

    invitations: list[InvitationResponseDTO]
    total_count: int
    page: int
    limit: int
