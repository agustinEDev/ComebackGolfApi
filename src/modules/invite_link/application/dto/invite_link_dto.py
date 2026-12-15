"""DTO de los enlaces de invitación por WhatsApp (ADR-066, ADR-067)."""

import datetime as dt
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field

from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind


class EstadoDeLaVista(StrEnum):
    """
    El `state` de la vista previa: el de la entrada (OPEN, CLOSED, FULL), anulado, y de un
    enlace personal, gastado o con quien mira ya jugando (ADR-066, ADR-067).
    """

    OPEN = "OPEN"
    CLOSED = "CLOSED"
    FULL = "FULL"
    REVOKED = "REVOKED"
    USED = "USED"
    ALREADY_PLAYING = "ALREADY_PLAYING"


class GetMyInviteLinkRequestDTO(BaseModel):
    """
    El creador pide el enlace de grupo de su torneo, o con `personal_for` el personal de un
    hueco de su partida rápida (ADR-067).
    """

    user_id: UUID
    target_kind: InviteTargetKind
    target_id: UUID
    personal_for: UUID | None = None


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
    personal_for: UUID | None = Field(
        None,
        description="El hueco (participant_id) de la partida para el que es el enlace "
        "personal; null en uno de grupo.",
    )
    used_at: dt.datetime | None = Field(
        None,
        description="Cuándo entró alguien con el enlace personal (de un solo uso); null si "
        "nadie. Usado, el creador saca otro para ese hueco.",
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
    state: str = Field(
        ...,
        description="OPEN, CLOSED, FULL o REVOKED. En uno personal, además: USED si ya lo "
        "gastó alguien (solo el estado, como REVOKED; a quien lo gastó y sigue dentro, OPEN), "
        "y ALREADY_PLAYING si quien mira con sesión ya juega en la partida.",
    )
    token: str = Field(..., description="El token canónico del enlace, el que firma el servidor.")
    requires_approval: bool = Field(
        False,
        description="Si el organizador revisará la entrada (solo torneos): entrar deja una "
        "solicitud.",
    )
    personal: bool = Field(
        False,
        description="Si es el enlace personal de un hueco de una partida (ADR-067): quien "
        "entra ocupa ese sitio.",
    )
    tee_color: str | None = Field(
        None,
        description="En uno personal que deja entrar, la barra del hueco, para pintarla "
        "elegida (quien entra puede cambiarla); null en un hueco de antes sin barra.",
    )
    tee_gender: str | None = Field(None, description="El género de esa barra, MALE o FEMALE.")
    tee_editable: bool = Field(
        False,
        description="En uno personal que deja entrar, si quien entra puede cambiar la barra: "
        "solo con la partida sin empezar; empezada, juega con la del hueco (otra: 409 "
        "TEE_LOCKED).",
    )


class JoinByInviteLinkRequestDTO(BaseModel):
    """
    Alguien con sesión entra con el token del enlace; con uno personal, en su hueco y con la
    barra que elija (`tee_color`, `tee_gender`), o la del hueco si no dice (ADR-067).
    """

    token: str
    user_id: UUID
    tee_color: str | None = None
    tee_gender: str | None = None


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
