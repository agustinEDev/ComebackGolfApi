"""DTO de los enlaces de invitación por WhatsApp (ADR-066)."""

import datetime as dt
from uuid import UUID

from pydantic import BaseModel, Field

from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind


class GetMyInviteLinkRequestDTO(BaseModel):
    """El creador pide el enlace de su torneo o su partida rápida."""

    user_id: UUID
    target_kind: InviteTargetKind
    target_id: UUID


class InviteLinkActionRequestDTO(BaseModel):
    """El creador saca otro enlace o anula el suyo."""

    user_id: UUID
    link_id: UUID


class InviteLinkResponseDTO(BaseModel):
    """El enlace del creador, con su token y su dirección para compartir."""

    id: UUID = Field(..., description="Id del enlace (para sacar otro o anularlo).")
    target_kind: InviteTargetKind
    target_id: UUID
    token: str = Field(..., description="El token del enlace, el final de su dirección.")
    url: str = Field(..., description="La dirección para compartir: <sitio>/i/<token>.")
    created_at: dt.datetime
    requires_approval: bool = Field(
        False,
        description="Si el organizador aprueba cada entrada (solo torneos): quien entra con "
        "él deja su solicitud.",
    )


class InviteLinkApprovalResponseDTO(InviteLinkResponseDTO):
    """El enlace tras cambiar la aprobación, y cuántas solicitudes entraron al apagarla."""

    approved_count: int = Field(
        0,
        description="Las solicitudes por este enlace que entraron al apagarla (solo al "
        "pasar de encendida a apagada); 0 en lo demás.",
    )


class SetInviteLinkApprovalRequestDTO(BaseModel):
    """El organizador enciende o apaga la aprobación de cada entrada de su enlace."""

    user_id: UUID
    link_id: UUID
    requires_approval: bool


class PreviewInviteLinkRequestDTO(BaseModel):
    """El token del enlace que se quiere ver, y quién lo mira, si tiene sesión."""

    token: str
    viewer_id: UUID | None = None


class ReservedSlotPreviewDTO(BaseModel):
    """Un hueco reservado sin ocupar: «¿Eres Juan?» (ADR-066)."""

    participant_id: UUID = Field(..., description="El id del hueco, para ocuparlo.")
    name: str = Field(..., description="El nombre que le puso el creador.")


class InviteLinkPreviewDTO(BaseModel):
    """
    Lo que se ve de un enlace sin sesión: quién invita (como se le ve, su alias) y lo justo del
    destino. Nada de sus jugadores.
    """

    target_kind: InviteTargetKind
    inviter_name: str | None = Field(
        None,
        description="Quien invita, como se le ve en la app (su alias si lo tiene). Null si "
        "su cuenta ya no está activa.",
    )
    target_name: str | None = Field(None, description="El torneo, o la partida si tiene nombre.")
    date: dt.date | None = Field(None, description="Primer día del torneo, o el de la partida.")
    course_name: str | None = Field(None, description="El campo (el primero del torneo).")
    format: str | None = Field(
        None,
        description="RYDER_CUP, STABLEFORD o MEDAL en un torneo; SINGLES, FOURBALL, "
        "FOURSOMES o el del partido libre en una partida.",
    )
    free_places: int | None = Field(
        None, description="Plazas libres; null en un torneo con franjas."
    )
    state: str = Field(..., description="OPEN, CLOSED, FULL o REVOKED.")
    token: str = Field(..., description="El token canónico del enlace, el que firma el servidor.")
    requires_approval: bool = Field(
        False,
        description="Si el organizador revisará la entrada (solo torneos): entrar deja una "
        "solicitud.",
    )
    reserved_slots: list[ReservedSlotPreviewDTO] = Field(
        default_factory=list,
        description="Los huecos reservados sin ocupar de una partida, mientras se pueden "
        "ocupar (`POST /invite-links/{token}/claim`); vacío si el enlace no deja entrar.",
    )


class JoinByInviteLinkRequestDTO(BaseModel):
    """
    Alguien con sesión entra con el token del enlace; con `participant_id`, ocupando ese
    hueco reservado de la partida (ADR-066).
    """

    token: str
    user_id: UUID
    participant_id: UUID | None = None


class JoinByInviteLinkResponseDTO(BaseModel):
    """Dónde ha entrado, y si ya estaba dentro."""

    target_kind: InviteTargetKind
    target_id: UUID
    already_in: bool = Field(
        ...,
        description="True solo si ya estaba dentro (aprobado): no ha cambiado nada. Con una "
        "solicitud, también repetida, es False: no está dentro.",
    )
    pending_approval: bool = Field(
        False,
        description="True si lo que tiene es una solicitud que el organizador aprobará o "
        "rechazará (el enlace de un torneo privado pide aprobar cada entrada), nueva o la "
        "que ya tenía.",
    )
