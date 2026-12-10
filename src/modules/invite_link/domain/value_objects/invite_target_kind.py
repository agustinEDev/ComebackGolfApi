"""A qué invita un enlace (ADR-066)."""

from enum import StrEnum


class InviteTargetKind(StrEnum):
    """Un torneo o una partida rápida."""

    COMPETITION = "COMPETITION"
    QUICK_MATCH = "QUICK_MATCH"
