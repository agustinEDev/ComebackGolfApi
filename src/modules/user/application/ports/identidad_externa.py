"""
Identidad Externa - Application Layer Port

Lo que un proveedor de identidad (Google, y los que vengan) demuestra de quien entra,
ya canjeado y comprobado por su adaptador. Con esto se resuelve la cuenta y se emite la
sesión sin saber de qué proveedor viene.
"""

from dataclasses import dataclass, field

from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider


@dataclass(frozen=True)
class IdentidadExterna:
    """Quién es, según su proveedor.

    Attributes:
        provider: El proveedor que lo demuestra
        subject: Su id en ese proveedor (el `sub`), estable para siempre
        email: El correo que da el proveedor; None si no lo da (solo vale con vínculo)
        email_verified: Si el proveedor ha verificado ese correo
        first_name: Nombre, si lo da
        last_name: Apellidos, si los da
        is_private_email: Un correo de reenvío del proveedor, no el suyo de verdad (None si
            el proveedor no lo dice)
        refresh_token: El refresh token del proveedor, si hay que guardarlo para revocar
        client_id: El client id con el que se canjeó, si el proveedor tiene varios
    """

    provider: OAuthProvider
    subject: str
    # Fuera del repr: un correo (quizá de reenvío) no va a un log ni a una traza
    # None si el proveedor no lo manda (Apple, a veces): basta con el vínculo ya hecho
    email: str | None = field(repr=False)
    email_verified: bool
    first_name: str
    last_name: str
    # None: el proveedor no lo dice (Google); Apple dice True o False
    is_private_email: bool | None = None
    # Un secreto: fuera del repr
    refresh_token: str | None = field(default=None, repr=False)
    client_id: str | None = None

    @property
    def nombre_del_proveedor(self) -> str:
        """El nombre para los mensajes y el log: «Google», como hasta ahora."""
        return self.provider.value.capitalize()
