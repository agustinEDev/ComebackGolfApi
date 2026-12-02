"""
El buzón de la app (CONTACT_EMAIL), visto desde el módulo social (1 dic 2026).

Las denuncias de jugadores llegan ahí, en texto plano. Lo cumple el mismo adaptador que
el formulario de contacto (`ContactMailer`, del módulo de soporte), que la composition
root inyecta sin que este módulo lo importe.
"""

from typing import Protocol


class IBuzonDeLaApp(Protocol):
    """Manda un aviso en texto plano al buzón de la app."""

    async def send(self, subject: str, text: str, reply_to: str | None) -> bool:
        """True si el proveedor lo aceptó. `reply_to`: a quién va «Responder»."""
        ...
