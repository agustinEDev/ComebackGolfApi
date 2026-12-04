"""
El cuerpo de `PATCH /users/me/preferences` y el idioma del alta (ADR-064).

| Caso | Cuerpo                                    | Resultado                                |
|------|-------------------------------------------|------------------------------------------|
| B1   | {language}, {time_zone} o los dos         | vale                                     |
| B2   | {} o los dos a null                       | error: al menos uno                      |
| B3   | idioma que no es es/en                    | error                                    |
| B4   | zona desconocida o de más de 64           | error, sin repetir lo recibido           |
| B5   | un campo de más                           | error (extra="forbid")                   |
| B6   | el esquema del idioma del alta            | un texto opcional, no una lista cerrada  |
| B7   | «ES», «es-ES», «en_GB», « en »            | «es» / «en», como en el alta             |
"""

import pytest
from pydantic import ValidationError

from src.modules.user.application.dto.preferences_dto import UpdateMyPreferencesRequestDTO
from src.modules.user.application.dto.user_dto import RegisterUserRequestDTO


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"language": "en"},
        {"time_zone": "America/Mexico_City"},
        {"language": "es", "time_zone": "Europe/Madrid"},
        {"language": "es", "time_zone": None},
    ],
)
def test_body_with_at_least_one_valid_preference_is_accepted(cuerpo):
    """Given un cuerpo con alguna preferencia válida / When se valida / Then vale (B1)."""
    dto = UpdateMyPreferencesRequestDTO.model_validate(cuerpo)

    assert (dto.language, dto.time_zone) == (cuerpo.get("language"), cuerpo.get("time_zone"))


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"language": None, "time_zone": None},
        {"language": "fr"},
        {"language": "es-XX-" + "y" * 40},
        {"language": 3},
        {"time_zone": "Mars/Olympus_Mons"},
        {"time_zone": "Europe/" + "X" * 60},
        {"language": "es", "extra": 1},
    ],
)
def test_body_without_preference_or_with_invalid_value_is_rejected(cuerpo):
    """Given un cuerpo sin preferencias o con una que no vale / Then error (B2-B5)."""
    with pytest.raises(ValidationError):
        UpdateMyPreferencesRequestDTO.model_validate(cuerpo)


def test_body_unknown_time_zone_error_does_not_echo_the_input():
    """
    Given: Una zona que no existe, con algo que parece un dato personal
    When: Se valida y se sacan los errores como los da la ruta (sin input ni contexto)
    Then: Ningún error repite lo recibido (B4)
    """
    zona = "Calle/Mayor_12"
    with pytest.raises(ValidationError) as error:
        UpdateMyPreferencesRequestDTO.model_validate({"time_zone": zona})

    errores = error.value.errors(include_url=False, include_context=False, include_input=False)
    assert zona not in str(errores)
    assert "Unknown time zone" in str(errores)


def test_sign_up_language_schema_is_an_optional_free_string():
    """
    Given: El esquema del registro
    Then: `language` es un texto opcional (sin lista cerrada: uno raro se ignora) (B6)
    """
    propiedad = RegisterUserRequestDTO.model_json_schema()["properties"]["language"]

    assert propiedad["anyOf"] == [{"type": "string"}, {"type": "null"}]
    assert "language" not in RegisterUserRequestDTO.model_json_schema().get("required", [])


@pytest.mark.parametrize(
    ("enviado", "idioma"), [("ES", "es"), ("es-ES", "es"), ("en_GB", "en"), (" en ", "en")]
)
def test_body_language_accepts_the_sign_up_forms(enviado, idioma):
    """Given las formas que acepta el alta / When se valida el cambio / Then su idioma (B7)."""
    assert UpdateMyPreferencesRequestDTO.model_validate({"language": enviado}).language == idioma
