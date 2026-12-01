"""
El buzón de la app (CONTACT_EMAIL), visto desde el módulo de usuarios (1 dic 2026).

Al borrarse o desactivarse una cuenta por su dueño, el de la app recibe un aviso con el
id de la cuenta y, si quedó desactivada, los motivos: la supresión de lo que queda se
termina a mano. Lo cumple el mismo adaptador que el formulario de contacto (`ContactMailer`,
del módulo de soporte), que la composition root inyecta sin que este módulo lo importe.
"""

from typing import Protocol


class IBuzonDeLaApp(Protocol):
    """Manda un aviso en texto plano al buzón de la app."""

    async def send(self, subject: str, text: str, reply_to: str | None) -> bool:
        """
        Args:
            subject: El asunto, en una línea
            text: El cuerpo, en texto plano
            reply_to: A quién va «Responder», o None para no poner ninguno

        Returns:
            True si el proveedor lo aceptó
        """
        ...
