"""
Apple Sign In Service Interface - Application Layer Port

El canje de un código de «Iniciar sesión con Apple» y la revocación de su refresh token
(ADR-060). El adaptador habla con appleid.apple.com; aquí solo el contrato.
"""

from abc import ABC, abstractmethod
from enum import StrEnum

from src.modules.user.application.ports.identidad_externa import IdentidadExterna


class ClienteDeApple(StrEnum):
    """
    Con qué cliente de Apple se pidió el código: cada uno tiene su client id.

    - WEB: la web, la PWA y la app de Android, con el Services ID (vuelta por la API).
    - NATIVO: la app de iOS, con la hoja nativa y el bundle id.
    """

    WEB = "web"
    NATIVO = "native"


class AppleSignInError(ValueError):
    """El canje o la revocación no salieron: código malo o caducado, token inválido o
    Apple sin responder. El mensaje nunca lleva el código, el token ni el correo."""


class AppleRevocacionImposibleError(AppleSignInError):
    """La revocación no puede salir nunca con esta configuración: un client id que no es
    ninguno de los nuestros, un token vacío o un client secret que no se puede firmar.
    Reintentarla no sirve: la cola la da por perdida al momento."""


class IAppleSignInService(ABC):
    """Puerto de «Iniciar sesión con Apple»."""

    @abstractmethod
    async def canjea(
        self,
        code: str,
        *,
        cliente: ClienteDeApple,
        raw_nonce: str,
        from_app: bool = False,
        identity_token: str | None = None,
    ) -> IdentidadExterna:
        """
        Canjea el código y comprueba el id_token que devuelve Apple.

        Args:
            code: El authorization code de Apple
            cliente: WEB (Services ID) o NATIVO (bundle id)
            raw_nonce: El nonce en claro que guardó el front; el id_token tiene que
                traer su SHA-256 en hexadecimal
            from_app: Solo con WEB: el código se pidió desde la app de Android, con la
                vuelta `/apple/app-callback` (Apple exige la misma en el canje)
            identity_token: Solo con NATIVO: el identityToken de la hoja. Si el id_token
                del canje no trae nonce, el nonce se comprueba en este (mismo `sub`)

        Returns:
            La identidad, con `provider=APPLE`, el `sub`, el correo si lo trae (None si no:
            basta para entrar con el vínculo hecho; sin vínculo lo rechaza quien resuelve
            la cuenta), si está verificado y si es de reenvío, el refresh token y el client
            id. Sin nombre: Apple no lo pone en el id_token (llega solo la primera vez, en
            la vuelta o en la hoja)

        Raises:
            AppleSignInError: Cualquier fallo del canje o del id_token
        """

    @abstractmethod
    async def revoca(self, refresh_token: str, client_id: str) -> None:
        """
        Revoca un refresh token de Apple (al desvincular o borrar la cuenta).

        Args:
            refresh_token: El token en claro
            client_id: El client id con el que se emitió (uno de los dos configurados)

        Apple sigue el RFC 7009: un token que ya no vale responde 200, como uno revocado.
        Cualquier otra respuesta (un 400 incluido) es un fallo que se reintenta.

        Raises:
            AppleRevocacionImposibleError: Nunca saldrá (client id ajeno, token vacío,
                client secret que no se firma)
            AppleSignInError: Apple no lo revocó o no respondió (se reintenta)
        """
