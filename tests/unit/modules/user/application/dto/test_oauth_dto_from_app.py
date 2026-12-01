"""
`from_app` en los cuerpos de Google (ADR-058): entrar y vincular.

Con él, el cliente solo dice sí o no; la dirección de retorno la pone el servidor.

    R1  sin el campo (el front de hoy)        | False
    R7  true / false de verdad                | ese valor
    R7  cualquier otra cosa ("true", 1, ...)  | no vale: nada de adivinar un sí
    R9  en el esquema público                 | booleano, con False por defecto
"""

import pytest
from pydantic import ValidationError

from src.modules.user.application.dto.oauth_dto import (
    GoogleLoginRequestDTO,
    LinkGoogleAccountRequestDTO,
)

LOS_DOS = [GoogleLoginRequestDTO, LinkGoogleAccountRequestDTO]
CUERPO = {"authorization_code": "code", "code_verifier": "v" * 43}


@pytest.mark.parametrize("dto", LOS_DOS)
def test_r1_sin_el_campo_no_viene_de_la_app(dto):
    """
    Given: El cuerpo que manda el front de hoy, sin `from_app`
    When: Se valida
    Then: False: el canje es el de siempre
    """
    assert dto.model_validate(CUERPO).from_app is False


@pytest.mark.parametrize("dto", LOS_DOS)
@pytest.mark.parametrize("valor", [True, False])
def test_r7_un_booleano_de_verdad_vale(dto, valor):
    """
    Given: `from_app` con true o false
    When: Se valida, como objeto y como JSON
    Then: Ese valor
    """
    assert dto.model_validate({**CUERPO, "from_app": valor}).from_app is valor
    cuerpo = f'{{"authorization_code":"code","code_verifier":"{"v" * 43}","from_app":{str(valor).lower()}}}'
    assert dto.model_validate_json(cuerpo).from_app is valor


@pytest.mark.parametrize("dto", LOS_DOS)
@pytest.mark.parametrize(
    "valor",
    ["true", "false", "yes", "1", "", 1, 0, 2, 1.0, None, [], [True], {}, {"a": 1}],
)
def test_r7_lo_que_no_es_un_booleano_no_vale(dto, valor):
    """
    Given: `from_app` con algo que no es un booleano
    When: Se valida
    Then: No vale: ni un «true» en texto ni un 1 se toman por un sí
    """
    with pytest.raises(ValidationError) as error:
        dto.model_validate({**CUERPO, "from_app": valor})

    assert [e["loc"] for e in error.value.errors()] == [("from_app",)]


@pytest.mark.parametrize("dto", LOS_DOS)
def test_r9_en_el_esquema_es_un_booleano_opcional(dto):
    """
    Given: El esquema público del cuerpo
    When: Se mira `from_app`
    Then: Booleano, con False por defecto, y no es obligatorio
    """
    esquema = dto.model_json_schema()

    assert esquema["properties"]["from_app"]["type"] == "boolean"
    assert esquema["properties"]["from_app"]["default"] is False
    assert "from_app" not in esquema.get("required", [])
