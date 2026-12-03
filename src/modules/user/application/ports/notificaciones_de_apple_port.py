"""
Las notificaciones de servidor a servidor de «Iniciar sesión con Apple» (ADR-062).

Apple avisa por POST a /auth/apple/notifications cuando un usuario deja de reenviar el
correo de reenvío, lo vuelve a activar, retira el permiso a la app o borra su Apple ID. El
aviso es un JWT firmado por Apple; el adaptador comprueba la firma y las claims y devuelve
solo lo que hace falta. Aquí, el contrato.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class TipoDeAvisoDeApple(StrEnum):
    """Los tipos de evento que manda Apple (el campo `type` de `events`)."""

    CORREO_DESACTIVADO = "email-disabled"
    CORREO_ACTIVADO = "email-enabled"
    PERMISO_RETIRADO = "consent-revoked"
    CUENTA_BORRADA = "account-delete"


class AvisoDeAppleInvalidoError(ValueError):
    """El aviso no es de Apple o no vale: firma, algoritmo, emisor, audiencia, fechas o un
    `events` sin la forma esperada. El mensaje nunca lleva el aviso ni sus datos."""


class AvisoDeAppleNoComprobableError(Exception):
    """El aviso no se puede comprobar AHORA: las claves de Apple no se pudieron pedir, o el
    `kid` no está y aún no se pueden volver a pedir. Pasajero: Apple lo reenvía (503)."""


@dataclass(frozen=True)
class AvisoDeApple:
    """
    Un aviso de Apple ya comprobado.

    Attributes:
        tipo: El tipo de evento; None si es uno que no conocemos (se acepta y se ignora)
        subject: El `sub` del usuario en Apple (nunca al log)
        ocurrio: Cuándo pasó, en UTC sin zona: `event_time`, o el `iat` del aviso si no
            trae uno válido (decide qué es tarde, ADR-062)
    """

    tipo: TipoDeAvisoDeApple | None
    subject: str
    ocurrio: datetime

    def __repr__(self) -> str:
        # Sin el `sub`: no va a un log ni a una traza
        return f"AvisoDeApple(tipo={self.tipo}, ocurrio={self.ocurrio})"


class ILectorDeAvisosDeApple(ABC):
    """Puerto: lee y comprueba el JWT de un aviso de Apple."""

    @abstractmethod
    async def lee(self, payload: str) -> AvisoDeApple:
        """
        Args:
            payload: El JWT tal cual llega en el cuerpo (`{"payload": "..."}`)

        Returns:
            El aviso comprobado

        Raises:
            AvisoDeAppleInvalidoError: Si no es de Apple o no vale
            AvisoDeAppleNoComprobableError: Si ahora no se puede comprobar (pasajero)
        """
