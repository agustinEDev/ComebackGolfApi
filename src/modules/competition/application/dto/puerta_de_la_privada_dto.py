"""Los DTO de la puerta de un torneo privado por su id (decisión del dueño, 11 dic 2026)."""

from uuid import UUID

from pydantic import BaseModel


class QuienMiraDTO(BaseModel):
    """Quién mira: su id, si es admin y su correo solo si lo ha verificado (F-07)."""

    viewer_id: UUID
    viewer_is_admin: bool = False
    viewer_email: str | None = None


class VeLaCompeticionRequestDTO(QuienMiraDTO):
    """Si ve ese torneo."""

    competition_id: UUID


class VeLaRondaRequestDTO(QuienMiraDTO):
    """Si ve el torneo de esa ronda."""

    round_id: UUID


class VeLaInscripcionRequestDTO(QuienMiraDTO):
    """Si ve el torneo de esa inscripción."""

    enrollment_id: UUID


class LaVeResponseDTO(BaseModel):
    """Si lo ve: `False` también si no existe, que se responde igual."""

    la_ve: bool
