"""
DTOs de las preferencias de la cuenta: idioma y zona horaria (ADR-064).

- El idioma del alta (registro, Google y Apple): opcional, y uno que no se entiende se
  ignora (None) en vez de rechazar el alta.
- `PATCH /users/me/preferences`: al menos uno de los dos; un idioma que no es «es» ni «en»
  o una zona que `zoneinfo` no conoce, 422. La ruta valida el cuerpo sin repetir lo
  recibido en el error.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.time_zone import MAX_LONGITUD_DE_LA_ZONA, TimeZone


def _idioma_del_alta(valor: object) -> str | None:
    """«es», «en», o None con cualquier otra cosa (nunca un error)."""
    idioma = Language.from_web(valor)
    return idioma.value if idioma is not None else None


# El idioma que usa la web al darse de alta. En el esquema, un texto: lo que no se
# entiende no falla, se ignora (un alta no se pierde por un idioma raro)
IdiomaDelAlta = Annotated[
    str | None,
    BeforeValidator(_idioma_del_alta),
    Field(
        default=None,
        description=(
            "Language the web is using: `es` or `en` (a regional tag such as `es-ES` is "
            "read as its language). Optional; any other value is ignored, never an error."
        ),
    ),
]


def idioma_de(codigo: str | None) -> Language | None:
    """El idioma de un DTO ya validado («es», «en» o None)."""
    return Language.from_code(codigo) if codigo is not None else None


def _idioma_del_cambio(valor: object) -> object:
    """
    Las mismas formas que el alta («ES», «es-ES», «en_GB» → «es»/«en»); lo demás pasa tal
    cual y la lista cerrada lo rechaza (422): aquí sí se pide un idioma.
    """
    if valor is None:
        return None
    idioma = Language.from_web(valor)
    return idioma.value if idioma is not None else valor


class UpdateMyPreferencesRequestDTO(BaseModel):
    """
    El cuerpo de `PATCH /users/me/preferences`, y lo que recibe el caso de uso con la
    cuenta de la sesión aparte (como `UpdateProfileUseCase`): lo que se quiere cambiar.
    La ruta lo valida; el caso de uso vuelve a pasar cada valor por su Value Object.
    """

    model_config = ConfigDict(extra="forbid")

    language: Annotated[Literal["es", "en"] | None, BeforeValidator(_idioma_del_cambio)] = Field(
        default=None,
        description=(
            "The account language: `es` or `en` (also `ES`, or a regional tag such as "
            "`es-ES` or `en_GB`, read as its language)."
        ),
    )
    time_zone: str | None = Field(
        default=None,
        max_length=MAX_LONGITUD_DE_LA_ZONA,
        description=(
            "IANA time zone name, exact case, e.g. `Europe/Madrid` (used for the push "
            "notifications' quiet hours)."
        ),
    )

    @field_validator("time_zone")
    @classmethod
    def _zona_conocida(cls, valor: str | None) -> str | None:
        """Una zona que `zoneinfo` conoce; el error no repite lo recibido."""
        if valor is not None:
            TimeZone(valor)
        return valor

    @model_validator(mode="after")
    def _al_menos_una(self) -> "UpdateMyPreferencesRequestDTO":
        if self.language is None and self.time_zone is None:
            raise ValueError("At least one of language or time_zone is required")
        return self


class PreferencesResponseDTO(BaseModel):
    """Las preferencias como quedan (null la que no tiene)."""

    language: Literal["es", "en"] | None = Field(
        ..., description="The account language, or null when it has none."
    )
    time_zone: str | None = Field(
        ..., description="The account IANA time zone, or null when it has none."
    )
