"""
Los rechazos por «contraseña ya usada» de cada enlace de recuperación (ADR-057).

Un rechazo no gasta el enlace, para que se pueda elegir otra con el mismo. Sin tope,
quien tuviera un enlace válido podía usarlo de oráculo de la contraseña actual y de
las anteriores durante su hora de vida, sin el freno del login, y cada intento cuesta
hasta 6 bcrypt (revisor de seguridad, 30 nov 2026). Decidido: al tercero, se gasta.

Cada intento RESERVA su plaza antes de comparar (los bcrypt tardan): contar solo al
acabar dejaba pasar a la vez todas las peticiones que llegaran juntas (/code-review).
"""

from abc import ABC, abstractmethod

RECHAZOS_POR_ENLACE = 3


class IRechazosDelEnlace(ABC):
    """Por hash del enlace (nunca el token en claro): rechazos e intentos en curso."""

    @abstractmethod
    def reserva(self, hash_del_enlace: str) -> bool:
        """Una plaza para comparar. False si entre rechazos y en curso ya van 3."""

    @abstractmethod
    def rechaza(self, hash_del_enlace: str) -> int:
        """La plaza reservada acaba en rechazo; devuelve los rechazos que lleva."""

    @abstractmethod
    def libera(self, hash_del_enlace: str) -> None:
        """La plaza reservada acaba sin rechazo por «ya usada»: queda libre."""

    @abstractmethod
    def reinicia(self) -> None:
        """Todo a cero (para los tests)."""
