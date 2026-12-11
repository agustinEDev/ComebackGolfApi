"""DTO de retirar lo que una partida rápida publicó para un jugador (ADR-066)."""

from uuid import UUID

from pydantic import BaseModel


class WithdrawPlayerActivityRequestDTO(BaseModel):
    """La partida, y el jugador al que el creador liberó el hueco que ocupó."""

    quick_match_id: str
    player_id: UUID


class WithdrawPlayerActivityResponseDTO(BaseModel):
    """Si tenía por ella su «campo nuevo»: hay que cedérselo después."""

    had_new_course: bool
