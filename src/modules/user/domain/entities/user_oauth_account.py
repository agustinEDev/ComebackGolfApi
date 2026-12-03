"""
User OAuth Account Entity - Domain Layer

Representa una cuenta OAuth vinculada a un usuario del sistema.
"""

from datetime import datetime

from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

from ..value_objects.oauth_account_id import OAuthAccountId
from ..value_objects.oauth_provider import OAuthProvider
from ..value_objects.user_id import UserId


class UserOAuthAccount:
    """
    Entidad que representa una cuenta OAuth vinculada a un usuario.

    Cada usuario puede tener una cuenta OAuth por proveedor (ej: una de Google).
    La entidad almacena el ID del proveedor para identificar al usuario en ese sistema.

    Attributes:
        id: Identificador único del registro
        user_id: Referencia al usuario del sistema
        provider: Proveedor OAuth (GOOGLE, etc.)
        provider_user_id: ID del usuario en el proveedor
        provider_email: Email del usuario en el proveedor
        created_at: Timestamp de vinculación
        refresh_token_cifrado: El refresh token del proveedor, cifrado (Apple: para
            revocarlo al desvincular o borrar la cuenta; ADR-060). Nunca en claro
        client_id: El client id con el que se canjeó (Apple: el Services ID de la web o
            el bundle id de la app); la revocación tiene que ir con el mismo
        is_private_email: El correo es uno de reenvío del proveedor (Apple: True o False);
            None en los proveedores que no lo dicen (Google)
        otro_refresh_token_cifrado, otro_client_id: El último token del OTRO cliente
            (Apple tiene dos: la web y la app de iOS). Se guarda para revocarlo también
            al desvincular o borrar la cuenta; mientras, nunca se revoca nada
        email_relay_disabled_at: Desde cuándo el usuario tiene desactivado en Apple el
            reenvío de su correo de reenvío (aviso `email-disabled`, ADR-062): lo que se le
            mande a ese correo no le llega. None: activo (o no es de reenvío, o Google)
        email_relay_event_at: La hora del último aviso de reenvío apuntado: uno anterior
            llega tarde y no cambia nada
    """

    def __init__(
        self,
        id: OAuthAccountId | None,
        user_id: UserId,
        provider: OAuthProvider,
        provider_user_id: str,
        provider_email: str,
        created_at: datetime | None = None,
        refresh_token_cifrado: str | None = None,
        client_id: str | None = None,
        is_private_email: bool | None = None,
        otro_refresh_token_cifrado: str | None = None,
        otro_client_id: str | None = None,
        email_relay_disabled_at: datetime | None = None,
        email_relay_event_at: datetime | None = None,
    ):
        self._id = id or OAuthAccountId.generate()
        self._user_id = user_id
        self._provider = provider
        self._provider_user_id = provider_user_id
        self._provider_email = provider_email
        self._created_at = created_at or ahora_utc_sin_zona()
        self._refresh_token_cifrado = refresh_token_cifrado
        self._client_id = client_id
        self._is_private_email: bool | None = is_private_email
        self._otro_refresh_token_cifrado = otro_refresh_token_cifrado
        self._otro_client_id = otro_client_id
        self._email_relay_disabled_at = email_relay_disabled_at
        self._email_relay_event_at = email_relay_event_at

    # === Read-only Properties ===

    @property
    def id(self) -> OAuthAccountId:
        return self._id

    @property
    def user_id(self) -> UserId:
        return self._user_id

    @property
    def provider(self) -> OAuthProvider:
        return self._provider

    @property
    def provider_user_id(self) -> str:
        return self._provider_user_id

    @property
    def provider_email(self) -> str:
        return self._provider_email

    @property
    def created_at(self) -> datetime:
        return self._created_at

    @property
    def refresh_token_cifrado(self) -> str | None:
        return self._refresh_token_cifrado

    @property
    def client_id(self) -> str | None:
        return self._client_id

    @property
    def is_private_email(self) -> bool | None:
        # None (NULL) en los proveedores que no lo dicen, como Google
        return self._is_private_email

    @property
    def email_relay_disabled_at(self) -> datetime | None:
        return self._email_relay_disabled_at

    @property
    def email_relay_event_at(self) -> datetime | None:
        return self._email_relay_event_at

    def apunta_el_reenvio(self, *, desactivado: bool, cuando: datetime) -> bool:
        """
        Apunta si Apple reenvía su correo de reenvío (avisos `email-disabled` /
        `email-enabled`, ADR-062). Solo cuenta uno posterior al último apuntado: uno anterior
        o del mismo segundo no cambia nada (el mismo otra vez, tampoco). Desactivado, se queda desde la primera vez.

        Returns:
            True si ha cambiado algo
        """
        # Solo uno ESTRICTAMENTE posterior: Apple da la hora en segundos, y dos avisos del
        # mismo segundo no dicen cuál fue antes; se queda el que ya se apuntó
        if self._email_relay_event_at is not None and cuando <= self._email_relay_event_at:
            return False
        antes = (self._email_relay_disabled_at, self._email_relay_event_at)
        if desactivado:
            self._email_relay_disabled_at = self._email_relay_disabled_at or cuando
        else:
            self._email_relay_disabled_at = None
        self._email_relay_event_at = cuando
        return antes != (self._email_relay_disabled_at, self._email_relay_event_at)

    def actualiza_el_token(self, refresh_token_cifrado: str, client_id: str) -> None:
        """
        Sustituye el refresh token guardado (cifrado) por el de un canje nuevo.

        Cada inicio de sesión con Apple da uno nuevo. Se guarda el último de CADA cliente
        (la web y la app de iOS): si el nuevo es de otro cliente que el guardado, el
        guardado pasa a ser «el otro» en vez de perderse, y los dos se revocan al
        desvincular o al borrar la cuenta. Nada se revoca aquí: revocar uno podría
        cortar la autorización del otro. Va con su client id: Apple solo revoca un
        token con el mismo con el que se emitió.

        Raises:
            ValueError: Si falta el token o el client id
        """
        if not refresh_token_cifrado or not client_id:
            raise ValueError("Refresh token and client id are both required")
        if self._refresh_token_cifrado and self._client_id and self._client_id != client_id:
            self._otro_refresh_token_cifrado = self._refresh_token_cifrado
            self._otro_client_id = self._client_id
        self._refresh_token_cifrado = refresh_token_cifrado
        self._client_id = client_id

    def tiene_token_de(self, client_id: str) -> bool:
        """Si guarda ya un token de ese cliente."""
        return any(cliente == client_id for _, cliente in self.tokens_guardados())

    def tokens_guardados(self) -> list[tuple[str, str]]:
        """Todos los tokens guardados (cifrados) con su client id, el último primero."""
        guardados = []
        if self._refresh_token_cifrado and self._client_id:
            guardados.append((self._refresh_token_cifrado, self._client_id))
        if self._otro_refresh_token_cifrado and self._otro_client_id:
            guardados.append((self._otro_refresh_token_cifrado, self._otro_client_id))
        return guardados

    @classmethod
    def create(
        cls,
        user_id: UserId,
        provider: OAuthProvider,
        provider_user_id: str,
        provider_email: str,
        *,
        refresh_token_cifrado: str | None = None,
        client_id: str | None = None,
        is_private_email: bool | None = None,
    ) -> "UserOAuthAccount":
        """
        Factory method para vincular una nueva cuenta OAuth.

        Args:
            user_id: ID del usuario del sistema
            provider: Proveedor OAuth
            provider_user_id: ID del usuario en el proveedor
            provider_email: Email del usuario en el proveedor
            refresh_token_cifrado: El refresh token del proveedor, ya cifrado (Apple)
            client_id: El client id del canje (Apple)
            is_private_email: Correo de reenvío del proveedor (Apple); None si no lo dice

        Returns:
            UserOAuthAccount nueva
        """
        account = cls(
            id=OAuthAccountId.generate(),
            user_id=user_id,
            provider=provider,
            provider_user_id=provider_user_id,
            provider_email=provider_email,
            created_at=ahora_utc_sin_zona(),
            refresh_token_cifrado=refresh_token_cifrado,
            client_id=client_id,
            is_private_email=is_private_email,
        )

        return account

    def __str__(self) -> str:
        # Sin el token cifrado: no va a un log ni a una traza
        return (
            f"UserOAuthAccount(id={self.id}, user_id={self.user_id}, "
            f"provider={self.provider}, provider_email={self.provider_email})"
        )

    def __repr__(self) -> str:
        return self.__str__()
