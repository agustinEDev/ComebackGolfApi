"""DTO del aviso «X se ha unido con tu enlace» (ADR-066)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class PublishInviteLinkJoinedRequestDTO(BaseModel):
    """
    Quién entró, en qué destino (`COMPETITION` o `QUICK_MATCH`) y de quién es el enlace.
    `target_name`: el nombre del torneo; `course_name`: el campo de la partida.
    `slot_name`: el hueco reservado que ocupó («Juan Pérez»), si entró en uno. Suena también
    con la partida terminada: el creador puede liberar a un impostor (decisión del dueño).
    """

    creator_id: UUID
    player_id: UUID
    target_kind: str
    target_id: UUID
    target_name: str | None = None
    course_name: str | None = None
    slot_name: str | None = None
    # Solo pide entrar: el enlace del torneo pide aprobar cada entrada (ADR-066)
    pending_approval: bool = False
    # Entró al apagar el organizador la aprobación: sustituye a «pide entrar» sin sonar y
    # con su fecha (ADR-066)
    silent: bool = False
    # Cuándo se le admitió: en silencio solo sustituye un «pide entrar» de antes de esto
    silent_admitted_at: datetime | None = None
