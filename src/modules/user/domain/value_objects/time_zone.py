"""
La zona horaria de la cuenta (preferencias, ADR-064): un nombre IANA que `zoneinfo`
conoce («Europe/Madrid», «America/Mexico_City»), de 64 caracteres como mucho.

Solo sirve para las horas de silencio de los avisos al móvil; la hora de salida de un
partido sigue en la zona del campo. Sin ella (las cuentas de antes), Madrid.
"""

from dataclasses import dataclass
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

MAX_LONGITUD_DE_LA_ZONA = 64


@cache
def _zonas_conocidas() -> frozenset[str]:
    """
    Las zonas que conoce `zoneinfo`, con sus mayúsculas: una lista cerrada, y no abrir lo
    que llegue con `ZoneInfo` (que en un disco sin distinguir mayúsculas, como el de un
    Mac, acepta «europe/madrid», y en Linux no). Se calcula una vez.
    """
    return frozenset(z for z in available_timezones() if not _no_es_una_zona(z))


# Ficheros que el tzdata del sistema trae junto a las zonas y que no lo son: en Linux,
# `available_timezones()` da también «localtime» (la hora del servidor), «posixrules»,
# «Factory» y las copias de «posix/» y «right/» (el CI lo destapó; el Mac no las trae)
_NO_SON_ZONAS = frozenset({"localtime", "posixrules", "Factory"})


def _no_es_una_zona(nombre: str) -> bool:
    return nombre in _NO_SON_ZONAS or nombre.startswith(("posix/", "right/"))


class InvalidTimeZoneError(ValueError):
    """La zona no existe o no tiene forma de zona. El mensaje nunca repite lo recibido."""


@dataclass(frozen=True)
class TimeZone:
    """Una zona horaria IANA que existe."""

    value: str

    def __post_init__(self) -> None:
        """
        Raises:
            InvalidTimeZoneError: Si no es texto, pasa de 64 o `zoneinfo` no la conoce
                (exacta, con sus mayúsculas)
        """
        if (
            not isinstance(self.value, str)
            or len(self.value) > MAX_LONGITUD_DE_LA_ZONA
            or self.value not in _zonas_conocidas()
        ):
            raise InvalidTimeZoneError("Unknown time zone")

    @property
    def zona(self) -> ZoneInfo:
        """La zona, para pasar horas a la del usuario."""
        return ZoneInfo(self.value)
