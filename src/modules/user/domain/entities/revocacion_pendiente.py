"""
Revocación Pendiente - Domain Layer

Un refresh token de Apple que hay que revocar y aún no se pudo (ADR-060): Apple no
respondió o falló al desvincular o al borrar la cuenta. Se guarda cifrado, con su
client id, y se reintenta (decidido el 2 dic 2026): mientras no se revoca, la app
sigue apareciendo en «Apps que usan tu ID de Apple» de esa persona.

No apunta a ninguna cuenta: se encola cuando la cuenta ya está desvinculada o borrada.
"""

import uuid
from datetime import datetime

from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class RevocacionPendiente:
    """
    Un token por revocar, con sus intentos.

    Attributes:
        id: Identificador de la fila
        token_cifrado: El refresh token, cifrado (nunca en claro)
        client_id: El client id con el que se emitió; Apple revoca solo con ese
        attempts: Intentos fallidos hasta ahora
        last_error_at: Cuándo falló el último, o None si aún no se reintentó
        created_at: Cuándo se encoló
    """

    def __init__(
        self,
        id: uuid.UUID,
        token_cifrado: str,
        client_id: str,
        attempts: int = 0,
        last_error_at: datetime | None = None,
        created_at: datetime | None = None,
    ):
        self._id = id
        self._token_cifrado = token_cifrado
        self._client_id = client_id
        self._attempts = attempts
        self._last_error_at = last_error_at
        self._created_at = created_at or ahora_utc_sin_zona()

    @classmethod
    def encola(cls, token_cifrado: str, client_id: str) -> "RevocacionPendiente":
        """
        Una revocación nueva, sin intentos.

        Raises:
            ValueError: Si falta el token o el client id
        """
        if not token_cifrado or not client_id:
            raise ValueError("Encrypted token and client id are both required")
        return cls(id=uuid.uuid4(), token_cifrado=token_cifrado, client_id=client_id)

    @property
    def id(self) -> uuid.UUID:
        return self._id

    @property
    def token_cifrado(self) -> str:
        return self._token_cifrado

    @property
    def client_id(self) -> str:
        return self._client_id

    @property
    def attempts(self) -> int:
        return self._attempts

    @property
    def last_error_at(self) -> datetime | None:
        return self._last_error_at

    @property
    def created_at(self) -> datetime:
        return self._created_at

    def anota_un_fallo(self, cuando: datetime | None = None) -> None:
        """Otro intento fallido: suma uno y apunta cuándo."""
        self._attempts += 1
        self._last_error_at = cuando or ahora_utc_sin_zona()

    def __repr__(self) -> str:
        # Sin el token, ni cifrado
        return f"RevocacionPendiente(id={self._id}, attempts={self._attempts})"
