"""Ayudas de los tests de la cola de avisos al móvil (ADR-063)."""

from datetime import datetime


def con_reloj(repositorio, cuando: datetime):
    """El repositorio de la cola, encolando con esa hora (la de producción es la de ahora)."""
    repositorio.reloj = lambda: cuando
    return repositorio


def hexadecimal(nombre: str) -> str:
    """Un token de iOS válido (hexadecimal de 64) que sale siempre igual de un nombre."""
    return nombre.encode().hex().ljust(64, "0")[:64]
