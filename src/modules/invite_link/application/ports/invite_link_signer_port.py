"""El puerto que firma y comprueba los tokens de los enlaces (ADR-066)."""

from abc import ABC, abstractmethod

from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId


class IInviteLinkSigner(ABC):
    """
    `token = b64url(id) + "." + b64url(HMAC-SHA256(k, id)[:16])`, con `k` derivada de la
    clave del servidor. No se guarda nada secreto: el token se recalcula.
    """

    @abstractmethod
    def sign(self, link_id: InviteLinkId) -> str:
        """El token del enlace."""

    @abstractmethod
    def verify(self, token: str) -> InviteLinkId | None:
        """El id si el token es bueno (comparado en tiempo constante); None si no."""
