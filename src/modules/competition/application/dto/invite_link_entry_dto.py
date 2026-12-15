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
    `already_in`: si ya estaba dentro (aprobado; entrar dos veces no cambia nada). Una
    solicitud no está dentro: `pending_approval`, la tenga de antes o no.
    """

    already_in: bool
    pending_approval: bool = False
    # Ya la tenía: la misma solicitud, sin nada nuevo que avisar
    repeated_request: bool = False


class GetCompetitionInviteCardRequestDTO(BaseModel):
    """De qué torneo se pide lo que enseña su enlace, y quién mira, si tiene sesión."""

    competition_id: UUID
    viewer_id: UUID | None = None


class PersonalInvitationSlotDTO(BaseModel):
    """Una invitación personal pendiente y a quién está atada, si a alguien (ADR-067)."""

    invitation_id: UUID
    bound_user_id: UUID | None = None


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
    is_private: bool = Field(
        ..., description="Si es privado: solo ahí se puede aprobar cada entrada (ADR-066)."
    )
    viewer_invited: bool = Field(
        False,
        description="Si quien mira (con sesión) ya está invitado: entraría directo aunque el "
        "enlace pida aprobar cada entrada.",
    )
    viewer_enrolled: bool = Field(
        False, description="Si quien mira (con sesión) ya está inscrito (aprobado)."
    )
    personal_state: EstadoDeLaEntrada = Field(
        EstadoDeLaEntrada.CLOSED,
        description="Si una invitación personal se aceptaría ahora (sus reglas, no las del "
        "enlace de grupo: ADR-067): OPEN, CLOSED o FULL.",
    )
    no_room_personal_invitations: list[UUID] = Field(
        default_factory=list,
        description="Las invitaciones personales que se quedaron sin plaza (ADR-067).",
    )
    personal_invitations: list["PersonalInvitationSlotDTO"] = Field(
        default_factory=list,
        description="Las invitaciones personales pendientes (por WhatsApp, ADR-067): cada una "
        "es el sitio de un enlace personal, con la cuenta a la que ya está atada.",
    )


class ApproveLinkRequestsRequestDTO(BaseModel):
    """El organizador apagó «aprobar cada entrada» en el enlace de su torneo (ADR-066)."""

    competition_id: UUID
    organizer_id: UUID
    # Solo las que entraron por ese enlace: las de otros (uno filtrado y anulado) siguen
    # pendientes hasta que se apague en el suyo (decisión del dueño, M2)
    invite_link_id: UUID


class ApproveLinkRequestsResponseDTO(BaseModel):
    """Quiénes entraron solos por el enlace, por orden de llegada."""

    user_ids: list[UUID] = []
