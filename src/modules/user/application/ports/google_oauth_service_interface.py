"""
Google OAuth Service Interface - Application Layer Port

Define el contrato para el servicio de autenticación con Google OAuth.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider


@dataclass
class GoogleUserInfo:
    """Información del usuario obtenida de Google OAuth."""

    google_user_id: str
    email: str
    first_name: str
    last_name: str
    email_verified: bool = False
    picture_url: str | None = None

    def como_identidad(self) -> IdentidadExterna:
        """Lo mismo, como identidad de cualquier proveedor (para resolver la cuenta)."""
        return IdentidadExterna(
            provider=OAuthProvider.GOOGLE,
            subject=self.google_user_id,
            email=self.email,
            email_verified=self.email_verified,
            first_name=self.first_name,
            last_name=self.last_name,
        )


class IGoogleOAuthService(ABC):
    """
    Puerto para el servicio de Google OAuth.

    Intercambia un authorization code por información del usuario de Google.
    """

    @abstractmethod
    async def exchange_code_for_user_info(
        self, authorization_code: str, code_verifier: str, from_app: bool = False
    ) -> GoogleUserInfo:
        """
        Intercambia un authorization code de Google por información del usuario.

        Args:
            authorization_code: Código de autorización de Google (del frontend)
            code_verifier: El verifier PKCE del code_challenge (obligatorio desde la 2.58.0)
            from_app: El código se pidió desde la app de las tiendas, con su propia
                dirección de retorno (ADR-058); Google exige la misma en el canje

        Returns:
            GoogleUserInfo con datos del usuario de Google

        Raises:
            ValueError: Si el código es inválido o expirado
        """
        pass
