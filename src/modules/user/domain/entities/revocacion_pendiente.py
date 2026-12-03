"""
Revocación Pendiente - Domain Layer

Un refresh token de Apple que hay que revocar (ADR-060), cifrado, con su client id y el
`sub` de Apple. Se encola en la misma transacción que quita el vínculo (desvincular,
tomar una cuenta sin verificar, restablecer la contraseña, borrar la cuenta) o al
rechazar un acceso tras el canje. Durante los primeros 2 minutos la intenta solo quien la
encoló; luego, el reintento, que la reclama por un plazo y, si falla, espera cada vez más
(1 min, 5 min, 30 min, 2 h y luego 12 h) hasta MAXIMO_DE_INTENTOS. Una que no puede salir
nunca se agota al momento. Las agotadas se quedan 30 días y se purgan. Mientras no se
revoca, la app sigue en «Apps que usan tu ID de Apple» de esa persona.

No apunta a ninguna cuenta (sin clave ajena): tiene que sobrevivir a la borrada.
"""

import uuid
from datetime import datetime, timedelta

from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

# Las esperas tras cada fallo (el primero, el segundo...): luego, cada 12 horas
ESPERAS_TRAS_FALLAR = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
)
ESPERA_DESPUES = timedelta(hours=12)
# Una recién encolada la intenta al momento quien la encoló; el reintento no la toca hasta
# pasado este rato, para no revocarla dos veces a la vez
ESPERA_DEL_INTENTO_INMEDIATO = timedelta(minutes=2)
# Unos 20 intentos: algo más de una semana. Después se deja la fila, sin reintentar
MAXIMO_DE_INTENTOS = 20


def espera_tras(fallos: int) -> timedelta:
    """Lo que se espera tras el fallo número `fallos` (desde 1)."""
    if 1 <= fallos <= len(ESPERAS_TRAS_FALLAR):
        return ESPERAS_TRAS_FALLAR[fallos - 1]
    return ESPERA_DESPUES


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
        next_attempt_at: Cuándo toca el siguiente intento; None: ya
        subject: El `sub` de Apple del token: si se vuelve a vincular, ya no se revoca
            (None en las filas de antes, que se revocan sin mirar)
    """

    def __init__(
        self,
        id: uuid.UUID,
        token_cifrado: str,
        client_id: str,
        attempts: int = 0,
        last_error_at: datetime | None = None,
        created_at: datetime | None = None,
        next_attempt_at: datetime | None = None,
        subject: str | None = None,
    ):
        self._id = id
        self._token_cifrado = token_cifrado
        self._client_id = client_id
        self._attempts = attempts
        self._last_error_at = last_error_at
        self._created_at = created_at or ahora_utc_sin_zona()
        self._next_attempt_at = next_attempt_at
        self._subject = subject

    @classmethod
    def encola(
        cls,
        token_cifrado: str,
        client_id: str,
        *,
        subject: str | None = None,
        ahora: datetime | None = None,
    ) -> "RevocacionPendiente":
        """
        Una revocación nueva, sin intentos. El reintento no la toma hasta pasado
        ESPERA_DEL_INTENTO_INMEDIATO: hasta entonces es de quien la encoló.

        Raises:
            ValueError: Si falta el token o el client id
        """
        if not token_cifrado or not client_id:
            raise ValueError("Encrypted token and client id are both required")
        creada = ahora or ahora_utc_sin_zona()
        return cls(
            id=uuid.uuid4(),
            token_cifrado=token_cifrado,
            client_id=client_id,
            created_at=creada,
            next_attempt_at=creada + ESPERA_DEL_INTENTO_INMEDIATO,
            subject=subject,
        )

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

    @property
    def subject(self) -> str | None:
        return self._subject

    @property
    def next_attempt_at(self) -> datetime | None:
        return self._next_attempt_at

    @property
    def agotada(self) -> bool:
        """Ya no se reintenta: falló MAXIMO_DE_INTENTOS veces."""
        return self._attempts >= MAXIMO_DE_INTENTOS

    def toca(self, ahora: datetime) -> bool:
        """Si toca intentarla ya: no agotada y pasada su espera."""
        if self.agotada:
            return False
        return self._next_attempt_at is None or self._next_attempt_at <= ahora

    def agota(self, cuando: datetime) -> None:
        """Se deja de intentar ya: la revocación no puede salir nunca (MAXIMO_DE_INTENTOS)."""
        self._attempts = max(self._attempts, MAXIMO_DE_INTENTOS)
        self._last_error_at = cuando
        self._next_attempt_at = None

    def reclamada_hasta(self, hasta: datetime) -> None:
        """La toma una vuelta del reintento hasta `hasta`: mientras, ninguna otra."""
        self._next_attempt_at = hasta

    def anota_un_fallo(self, cuando: datetime | None = None) -> None:
        """Otro intento fallido: suma uno, apunta cuándo y cuándo toca el siguiente."""
        self._attempts += 1
        self._last_error_at = cuando or ahora_utc_sin_zona()
        self._next_attempt_at = self._last_error_at + espera_tras(self._attempts)

    def __repr__(self) -> str:
        # Sin el token, ni cifrado
        return f"RevocacionPendiente(id={self._id}, attempts={self._attempts})"
