"""
El token de avisos de un dispositivo (ADR-063).

Lo da Apple (APNs) o Google (FCM) a la app instalada, y es lo que hace falta para
mandarle un aviso. Es un secreto a medias: con él y la clave del proveedor se le puede
escribir a ese teléfono, así que **nunca** sale en un log ni en una respuesta: su
`repr` no lo enseña, y los errores no lo repiten.
"""

import re
from dataclasses import dataclass, field
from enum import StrEnum

# Los de APNs son 64 hexadecimales y los de FCM unos 160: 1024 deja margen. No más: el
# token lleva un índice único (btree), y Postgres no admite claves de más de ~2700 bytes
# (revisión del 3 dic 2026; la tabla aprobada decía 4096)
MAX_LONGITUD_DEL_TOKEN = 1024

# Lo que usan APNs (hexadecimal) y FCM (letras, cifras, `:`, `-`, `_`): sin espacios,
# saltos de línea ni nada que pueda romper una cabecera o un log
_ALFABETO_DEL_TOKEN = re.compile(r"[A-Za-z0-9:_.\-]+")
# El de APNs va en la ruta de la URL: solo hexadecimal, de 64 a 200 caracteres
_TOKEN_DE_APNS = re.compile(r"[0-9A-Fa-f]{64,200}")


class PushTokenInvalidoError(ValueError):
    """El token, su plataforma o su entorno no valen. El mensaje nunca lleva el token."""


class PushPlatform(StrEnum):
    """De qué tienda es la app que pidió el token: a quién se le manda el aviso."""

    IOS = "IOS"
    ANDROID = "ANDROID"


class ApnsEnvironment(StrEnum):
    """
    El entorno de APNs del token de iOS: la app de la tienda (y TestFlight) usa el de
    producción; la que se instala desde Xcode, el de pruebas. Un token de uno no vale
    en el otro.
    """

    PRODUCTION = "production"
    SANDBOX = "sandbox"


@dataclass(frozen=True)
class PushToken:
    """El token de un dispositivo, con su plataforma y, en iOS, su entorno de APNs."""

    platform: PushPlatform
    # Fuera del repr: un log o una excepción con el objeto no lo enseñan
    value: str = field(repr=False)
    apns_environment: ApnsEnvironment | None = None

    def __post_init__(self) -> None:
        """Comprueba las reglas también al reconstruirlo desde la base de datos."""
        if not isinstance(self.platform, PushPlatform):
            raise PushTokenInvalidoError("Plataforma desconocida.")
        if not self.value or not self.value.strip():
            raise PushTokenInvalidoError("El token está vacío.")
        if len(self.value) > MAX_LONGITUD_DEL_TOKEN:
            raise PushTokenInvalidoError(f"El token pasa de {MAX_LONGITUD_DEL_TOKEN} caracteres.")
        if not _ALFABETO_DEL_TOKEN.fullmatch(self.value):
            raise PushTokenInvalidoError("El token lleva caracteres que no admite.")
        if self.platform is PushPlatform.IOS and not _TOKEN_DE_APNS.fullmatch(self.value):
            raise PushTokenInvalidoError("Un token de iOS es hexadecimal, de 64 a 200 caracteres.")
        if self.platform is PushPlatform.ANDROID and self.apns_environment is not None:
            raise PushTokenInvalidoError("El entorno de APNs es solo de iOS.")
        if self.platform is PushPlatform.IOS and not isinstance(
            self.apns_environment, ApnsEnvironment
        ):
            raise PushTokenInvalidoError("Un token de iOS necesita su entorno de APNs.")

    @classmethod
    def crear(cls, platform: str, value: str, apns_environment: str | None) -> "PushToken":
        """
        Desde lo que manda la app. En iOS sin entorno, el de producción: el de la tienda
        y TestFlight (decisión pendiente de confirmar, ver ADR-063).

        Raises:
            PushTokenInvalidoError: si algo no vale (sin repetir el token)
        """
        try:
            plataforma = PushPlatform(platform)
        except ValueError:
            raise PushTokenInvalidoError("Plataforma desconocida.") from None
        entorno: ApnsEnvironment | None = None
        if apns_environment is not None:
            try:
                entorno = ApnsEnvironment(apns_environment)
            except ValueError:
                raise PushTokenInvalidoError("Entorno de APNs desconocido.") from None
        elif plataforma is PushPlatform.IOS:
            entorno = ApnsEnvironment.PRODUCTION
        return cls(platform=plataforma, value=value, apns_environment=entorno)

    def __str__(self) -> str:
        """Sin el token: solo la plataforma y el entorno."""
        return repr(self)
