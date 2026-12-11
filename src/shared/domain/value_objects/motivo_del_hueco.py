"""Por qué no se ocupa un hueco reservado de una partida rápida (ADR-066)."""

from enum import StrEnum


class MotivoDelHueco(StrEnum):
    """Lo comparten quien ocupa (la partida) y quien lo pide (el enlace), sin acoplarse."""

    # Ya lo ocupó otro, o ese participante no es un hueco libre
    SLOT_TAKEN = "SLOT_TAKEN"
    # Quien lo pide ya juega en la partida
    ALREADY_PLAYING = "ALREADY_PLAYING"
