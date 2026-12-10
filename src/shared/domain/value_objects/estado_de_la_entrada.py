"""
Si se puede entrar en un torneo o una partida rápida con un enlace (ADR-066).

Una sola regla para los dos destinos, y el mismo valor en lo que se enseña (la vista
previa) y en el motivo cuando no se entra.
"""

from enum import StrEnum


class EstadoDeLaEntrada(StrEnum):
    """Abierta, cerrada (o empezada) o sin plazas."""

    OPEN = "OPEN"
    CLOSED = "CLOSED"
    FULL = "FULL"


def estado_de_la_entrada(*, abierta: bool, libres: int | None) -> EstadoDeLaEntrada:
    """Cerrada manda sobre llena; sin cupo que contar (`libres` None), abierta es OPEN."""
    if not abierta:
        return EstadoDeLaEntrada.CLOSED
    if libres is not None and libres <= 0:
        return EstadoDeLaEntrada.FULL
    return EstadoDeLaEntrada.OPEN
