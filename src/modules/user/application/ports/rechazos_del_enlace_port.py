"""
Los rechazos por «contraseña ya usada» de cada enlace de recuperación (ADR-057).

Un rechazo no gasta el enlace, para que se pueda elegir otra con el mismo. Sin tope,
quien tuviera un enlace válido podía usarlo de oráculo de la contraseña actual y de
las anteriores durante su hora de vida, sin el freno del login, y cada intento cuesta
hasta 6 bcrypt (revisor de seguridad, 30 nov 2026). Decidido: al tercero, se gasta.
"""

from abc import ABC, abstractmethod

RECHAZOS_POR_ENLACE = 3


class IRechazosDelEnlace(ABC):
    """Cuenta los rechazos de cada enlace, por su hash (nunca el token en claro)."""

    @abstractmethod
    def apunta(self, hash_del_enlace: str) -> int:
        """Apunta un rechazo y devuelve cuántos lleva ese enlace con este."""

    @abstractmethod
    def reinicia(self) -> None:
        """Todo a cero (para los tests)."""
