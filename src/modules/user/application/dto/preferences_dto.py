"""
DTOs de las preferencias de la cuenta: idioma y zona horaria (ADR-064).

- El idioma del alta (registro, Google y Apple): opcional, y uno que no se entiende se
  ignora (None) en vez de rechazar el alta.
- `PATCH /users/me/preferences`: al menos uno de los dos; un idioma que no es «es» ni «en»
  o una zona que `zoneinfo` no conoce, 422. La ruta valida el cuerpo sin repetir lo
  recibido en el error.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.time_zone import MAX_LONGITUD_DE_LA_ZONA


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


class UpdatePreferencesBodyDTO(BaseModel):
    """
    El cuerpo de `PATCH /users/me/preferences`: lo que se quiere cambiar. Lo valida la
    ruta (forma y al menos uno); si la zona existe lo decide el caso de uso, que sabe qué
    hacer con una que no (ADR-064).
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
            "notifications' quiet hours). One the server does not know is ignored when a "
            "valid language comes with it; alone, it is a 422."
        ),
    )

    # «Al menos una» también la exige la entidad (`User.update_preferences`): defensa en
    # profundidad. Aquí da el 422 con su mensaje antes de tocar nada; allí protege a
    # cualquier otro que la llame
    @model_validator(mode="after")
    def _al_menos_una(self) -> "UpdatePreferencesBodyDTO":
        if self.language is None and self.time_zone is None:
            raise ValueError("At least one of language or time_zone is required")
        return self


class UpdateMyPreferencesRequestDTO(BaseModel):
    """Lo que recibe el caso de uso: la cuenta de la sesión (nunca del cuerpo) y lo que cambia."""

    user_id: str = Field(..., min_length=1)
    language: Literal["es", "en"] | None = None
    time_zone: str | None = Field(default=None, max_length=MAX_LONGITUD_DE_LA_ZONA)


class PreferencesResponseDTO(BaseModel):
    """Las preferencias como quedan (null la que no tiene)."""

    language: Literal["es", "en"] | None = Field(
        ..., description="The account language, or null when it has none."
    )
    time_zone: str | None = Field(
        ..., description="The account IANA time zone, or null when it has none."
    )
