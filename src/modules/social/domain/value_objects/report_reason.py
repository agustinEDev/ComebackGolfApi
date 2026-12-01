"""Value Object: el motivo de una denuncia de un jugador (1 dic 2026)."""

from enum import StrEnum


class ReportReason(StrEnum):
    """Por qué se denuncia a un jugador. Lo demás va en los detalles, con OTHER."""

    INAPPROPRIATE_PHOTO = "INAPPROPRIATE_PHOTO"
    OFFENSIVE_NAME = "OFFENSIVE_NAME"
    IMPERSONATION = "IMPERSONATION"
    HARASSMENT = "HARASSMENT"
    OTHER = "OTHER"
