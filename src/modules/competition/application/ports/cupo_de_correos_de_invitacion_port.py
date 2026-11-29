"""El tope diario de correos de invitación por organizador (auditoría v2, V-01)."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from src.modules.user.domain.value_objects.user_id import UserId

# Correos de invitación por organizador en 24 horas, invitando y reabriendo. Mailgun y
# Resend dan unos 200 al día entre los dos, y son los únicos que pueden mandar los de
# verificar la cuenta y restablecer la contraseña (Brevo reescribe los enlaces). Igual
# para todas las cuentas hasta el plan de pago, que lo hará por plan (Agustín, 29 nov 2026)
CORREOS_DE_INVITACION_POR_DIA = 50


@dataclass(frozen=True)
class ReservaDeCorreo:
    """Un correo reservado: de quién y cuándo, para devolver justo ese si no sale."""

    organizador: UserId
    instante: datetime


class ICupoDeCorreosDeInvitacion(ABC):
    """
    Cuántos correos de invitación le quedan hoy a un organizador.

    Cuenta los correos que salen, no las invitaciones guardadas: reabrir las
    inscripciones reenvía el correo sin crear filas, y borrar una competición borra
    las suyas.
    """

    @abstractmethod
    def reserva(self, organizador: UserId) -> ReservaDeCorreo | None:
        """Reserva un correo de este organizador. None si ya agotó el de hoy."""

    @abstractmethod
    def devuelve(self, reserva: ReservaDeCorreo) -> None:
        """Devuelve ESA reserva, que al final no se mandó, y no otra que llegara
        después del mismo organizador (CodeRabbit en BE #99)."""
