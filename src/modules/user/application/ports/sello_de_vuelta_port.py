"""
Sello de Vuelta - Application Layer Port

Apple vuelve a la API con un POST (form_post) que trae el código; la API se lo pasa al
front sellado en un ticket que caduca a los 5 minutos (ADR-060), y el front lo devuelve
con el nonce para canjearlo. El código nunca va en claro por la URL ni por el front.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class VueltaDeApple:
    """
    Lo que va dentro del ticket.

    Attributes:
        code: El authorization code de Apple
        from_app: Volvió por `/apple/app-callback` (la app de Android)
        iat: Cuándo se selló, en segundos desde la época
        first_name: El nombre, solo la primera vez que entra con Apple
        last_name: Los apellidos, solo la primera vez
    """

    # Fuera del repr: ni el código ni el nombre van a un log
    code: str = field(repr=False)
    from_app: bool
    iat: int
    first_name: str | None = field(default=None, repr=False)
    last_name: str | None = field(default=None, repr=False)


class TicketInvalidoError(ValueError):
    """Ticket caducado, manipulado o mal formado. El mensaje no dice cuál."""


class ISelloDeVuelta(ABC):
    """Sella y abre el ticket de vuelta."""

    @abstractmethod
    def sella(
        self,
        code: str,
        *,
        from_app: bool,
        first_name: str | None = None,
        last_name: str | None = None,
    ) -> str:
        """El ticket, ahora: cifrado y con su hora."""

    @abstractmethod
    def abre(self, ticket: str) -> VueltaDeApple:
        """
        Lo que lleva el ticket.

        Raises:
            TicketInvalidoError: Caducado (más de 5 minutos), manipulado o mal formado
        """
