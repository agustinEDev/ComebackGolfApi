"""DTOs de lo que en las competiciones espera a un jugador (ADR-063, el número del icono)."""

from pydantic import BaseModel, Field


class CountMyPendingActionsRequestDTO(BaseModel):
    """Quién pregunta y, si lo tiene verificado, su correo (casa invitaciones, F-07)."""

    user_id: str
    verified_email: str | None = None


class MyPendingActionsCountDTO(BaseModel):
    """
    Cuántas cosas le esperan, por tipo, contadas como las cuenta «Requiere tu atención»
    de la web: una por invitación, solicitud, sesión sin partidos, partido, sobre, plaza y
    competición con hándicaps sin actualizar.
    """

    invitations: int = Field(0, ge=0)
    enrollment_requests: int = Field(0, ge=0)
    sessions_without_matches: int = Field(0, ge=0)
    matches: int = Field(0, ge=0)
    envelopes: int = Field(0, ge=0)
    assigned_places: int = Field(0, ge=0)
    handicaps_not_updated: int = Field(0, ge=0)

    @property
    def total(self) -> int:
        """La suma de todo."""
        return (
            self.invitations
            + self.enrollment_requests
            + self.sessions_without_matches
            + self.matches
            + self.envelopes
            + self.assigned_places
            + self.handicaps_not_updated
        )
