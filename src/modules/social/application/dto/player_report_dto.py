"""DTOs de las denuncias de jugadores (1 dic 2026)."""

from pydantic import BaseModel, Field

from src.modules.social.domain.entities.player_report import MAX_DETAILS_LENGTH
from src.modules.social.domain.value_objects.report_reason import ReportReason


class ReportPlayerBodyDTO(BaseModel):
    """El cuerpo de POST /users/{user_id}/report."""

    reason: ReportReason
    details: str | None = Field(
        None,
        max_length=MAX_DETAILS_LENGTH,
        description="Lo que quiera añadir quien denuncia, en texto plano (opcional).",
    )


class ReportPlayerRequestDTO(BaseModel):
    """Quién denuncia a quién, por qué y con qué detalles."""

    reporter_id: str
    reported_id: str
    reason: ReportReason
    details: str | None = Field(None, max_length=MAX_DETAILS_LENGTH)


class ReportPlayerResponseDTO(BaseModel):
    """El acuse: la denuncia está guardada."""

    message: str
