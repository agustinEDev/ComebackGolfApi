"""DTO del aviso «X se ha unido con tu enlace» (ADR-066)."""

from uuid import UUID

from pydantic import BaseModel


class PublishInviteLinkJoinedRequestDTO(BaseModel):
    """
    Quién entró, en qué destino (`COMPETITION` o `QUICK_MATCH`) y de quién es el enlace.
    `target_name`: el nombre del torneo; `course_name`: el campo de la partida.
    `slot_name`: el hueco reservado que ocupó («Juan Pérez»), si entró en uno; `quiet`, sin
    alerta (lo ocupó con la partida ya terminada).
    """

    creator_id: UUID
    player_id: UUID
    target_kind: str
    target_id: UUID
    target_name: str | None = None
    course_name: str | None = None
    slot_name: str | None = None
    quiet: bool = False
