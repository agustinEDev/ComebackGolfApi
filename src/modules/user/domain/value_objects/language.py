"""
El idioma de la cuenta (preferencias, ADR-064): español o inglés, los dos de la web.

Lo guarda el alta (el idioma que usa la web en ese momento) y lo cambia
`PATCH /users/me/preferences`. Sin él (las cuentas de antes), los avisos al móvil lo
sacan del país, como siempre.
"""

from enum import StrEnum

# Lo que ocupa un código de idioma guardado («es», «en»)
LONGITUD_DEL_IDIOMA = 2


class InvalidLanguageError(ValueError):
    """El idioma no es uno de los de la aplicación. El mensaje nunca repite lo recibido."""


class Language(StrEnum):
    """Los idiomas de la aplicación."""

    ES = "es"
    EN = "en"

    @classmethod
    def from_code(cls, code: str) -> "Language":
        """
        El idioma de ese código, exacto («es» o «en»).

        Raises:
            InvalidLanguageError: Si no es uno de los dos
        """
        try:
            return cls(code)
        except ValueError:
            raise InvalidLanguageError("Unsupported language") from None

    @classmethod
    def from_web(cls, value: object) -> "Language | None":
        """
        El idioma que manda la web al darse de alta, sin fallar nunca: «es», «en» o con
        su región («es-ES», «en_GB»), sin mirar mayúsculas. Cualquier otra cosa, None:
        un idioma raro no puede tumbar un alta.
        """
        if not isinstance(value, str) or len(value) > _MAX_LONGITUD_DE_LA_ETIQUETA:
            return None
        principal = value.strip().replace("_", "-").split("-", 1)[0].lower()
        try:
            return cls(principal)
        except ValueError:
            return None


# Una etiqueta BCP 47 de idioma y región («es-419», «en-GB») cabe de sobra
_MAX_LONGITUD_DE_LA_ETIQUETA = 35
