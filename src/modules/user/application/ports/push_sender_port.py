"""
El envío de un aviso a un dispositivo (ADR-063): APNs para iOS y FCM para Android.

Los adaptadores viven en infraestructura con sus hosts fijos en el código; aquí solo lo
que el envío necesita saber del resultado: llegó, el dispositivo ya no vale (se quita su
token) o falló (se reintenta).
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken


class ResultadoDelEnvio(StrEnum):
    """Lo que dijo el proveedor."""

    SENT = "SENT"
    # APNs 410, o 400 BadDeviceToken/Unregistered; FCM UNREGISTERED o un token inválido
    INVALID_DEVICE = "INVALID_DEVICE"
    FAILED = "FAILED"


@dataclass(frozen=True)
class Entrega:
    """
    Lo que dijo el proveedor de un envío. `invalido_desde` (UTC, sin zona): desde cuándo
    sabe Apple que el dispositivo ya no vale (el `timestamp` de su 410); un token guardado
    después es otro registro y no se quita.
    """

    resultado: ResultadoDelEnvio
    invalido_desde: datetime | None = None


@dataclass(frozen=True)
class MensajePush:
    """
    Lo que llega al teléfono. Con `cuerpo`, una alerta (suena); sin él, solo el número.
    `ruta`: la pantalla interna que abre al tocarla.
    """

    numero: int
    cuerpo: str | None = None
    ruta: str | None = None
    # Hasta cuándo puede entregarla el proveedor si el teléfono no está (UTC, sin zona);
    # sin ella (el número), solo ahora
    caduca: datetime | None = field(default=None, compare=False)

    @property
    def es_alerta(self) -> bool:
        return self.cuerpo is not None


class IPushSender(Protocol):
    """Manda un mensaje a un dispositivo por el proveedor de su plataforma."""

    def acepta(self, plataforma: PushPlatform) -> bool:
        """Si hay proveedor configurado para esa plataforma."""
        ...

    async def envia(self, token: PushToken, mensaje: MensajePush) -> Entrega:
        """Nunca lanza por un fallo del proveedor: lo devuelve como FAILED."""
        ...
