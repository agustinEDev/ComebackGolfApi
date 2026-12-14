"""
El listado de competiciones dice en OpenAPI que cada elemento es la tarjeta entera o la
reducida, distinguidas por `limited` (ADR-066, 11 dic 2026).
"""

from main import app as fastapi_app


def test_the_listing_declares_the_limited_discriminator():
    """
    Given: El esquema OpenAPI de la app
    When: Se mira la respuesta de `GET /competitions`
    Then: Un oneOf de las dos tarjetas con el discriminador `limited` (false entera, true
          reducida), y cada una con su `limited` constante
    """
    esquema = fastapi_app.openapi()
    respuesta = esquema["paths"]["/api/v1/competitions"]["get"]["responses"]["200"]
    elemento = respuesta["content"]["application/json"]["schema"]["items"]
    entera = "#/components/schemas/CompetitionResponseDTO"
    reducida = "#/components/schemas/LimitedCompetitionCardDTO"

    assert elemento["discriminator"] == {
        "propertyName": "limited",
        "mapping": {"false": entera, "true": reducida},
    }
    assert {r["$ref"] for r in elemento["oneOf"]} == {entera, reducida}
    tarjetas = esquema["components"]["schemas"]
    assert tarjetas["CompetitionResponseDTO"]["properties"]["limited"]["const"] is False
    assert tarjetas["LimitedCompetitionCardDTO"]["properties"]["limited"]["const"] is True
