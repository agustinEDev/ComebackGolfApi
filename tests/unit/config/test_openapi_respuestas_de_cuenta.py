"""
Las rutas de cuenta documentan en OpenAPI las respuestas con código que devuelven.

El probador de la release (8 nov 2026) vio que `PATCH /users/security` devolvía 401 y
409 con `error_code` sin documentarlos, y lo mismo el 401/423 del login y el 400 de
desvincular Google: quien lea `/docs` no sabría qué esperar.
"""

import pytest

from main import app as fastapi_app


@pytest.mark.parametrize(
    ("ruta", "metodo", "codigos"),
    [
        ("/api/v1/users/security", "patch", {"400", "401", "403", "404", "409", "429"}),
        ("/api/v1/auth/login", "post", {"401", "403", "423", "429"}),
        ("/api/v1/auth/google/unlink", "delete", {"400", "403"}),
        # Apple (ADR-060)
        ("/api/v1/auth/apple/callback", "post", {"303", "404", "429"}),
        ("/api/v1/auth/apple/app-callback", "post", {"303", "404", "429"}),
        ("/api/v1/auth/apple", "post", {"400", "403", "404", "409", "429"}),
        ("/api/v1/auth/apple/native", "post", {"400", "403", "404", "409", "429"}),
        ("/api/v1/auth/apple/link", "post", {"400", "403", "404", "409"}),
        ("/api/v1/auth/apple/native/link", "post", {"400", "403", "404", "409"}),
        ("/api/v1/auth/apple/unlink", "delete", {"400", "403", "404", "409"}),
        # El código por correo (ADR-061) y los avisos de Apple (ADR-062)
        ("/api/v1/auth/reauthenticate", "post", {"400", "401", "409", "429"}),
        ("/api/v1/auth/reauthenticate/code", "post", {"403", "409", "429", "502"}),
        ("/api/v1/auth/apple/notifications", "post", {"200", "400", "404", "413", "429", "503"}),
    ],
)
def test_the_account_route_documents_its_error_responses(ruta, metodo, codigos):
    """
    Given: El esquema OpenAPI de la app
    When: Se mira una ruta de cuenta que devuelve errores con código
    Then: Declara cada una de esas respuestas
    """
    respuestas = fastapi_app.openapi()["paths"][ruta][metodo]["responses"]

    assert codigos <= set(respuestas)


@pytest.mark.parametrize(
    ("ruta", "metodo", "estado", "dice", "no_dice"),
    [
        # Los códigos que la respuesta lleva de verdad, nombrados
        ("/api/v1/users/security", "patch", "401", "CURRENT_PASSWORD_INCORRECT", None),
        ("/api/v1/users/security", "patch", "409", "EMAIL_ALREADY_IN_USE", None),
        ("/api/v1/users/security", "patch", "403", "TERMS_NOT_ACCEPTED", None),
        # El 429 del login es el de cualquier límite, sin `error_code` (/code-review)
        ("/api/v1/auth/login", "post", "429", "429", "error_code"),
    ],
)
def test_the_documented_response_names_only_the_codes_it_carries(
    ruta, metodo, estado, dice, no_dice
):
    """
    Given: El esquema OpenAPI de la app
    When: Se lee la descripción de una respuesta documentada
    Then: Nombra el `error_code` que lleva, y no promete uno que no lleva
    """
    descripcion = fastapi_app.openapi()["paths"][ruta][metodo]["responses"][estado]["description"]

    assert dice in descripcion or dice == estado
    if no_dice:
        assert no_dice not in descripcion


@pytest.mark.parametrize(
    ("ruta", "metodo", "estado", "codigo"),
    [
        ("/api/v1/auth/apple", "post", "400", "APPLE_AUTH_FAILED"),
        ("/api/v1/auth/apple", "post", "400", "APPLE_EMAIL_MISSING"),
        ("/api/v1/auth/apple", "post", "400", "APPLE_EMAIL_NOT_VERIFIED"),
        ("/api/v1/auth/apple", "post", "403", "ACCOUNT_DEACTIVATED"),
        ("/api/v1/auth/apple", "post", "409", "APPLE_ACCOUNT_LINKED_TO_ANOTHER_APPLE"),
        ("/api/v1/auth/apple/link", "post", "403", "REAUTHENTICATION_REQUIRED"),
        ("/api/v1/auth/apple/link", "post", "403", "APPLE_LINK_NEEDS_VERIFIED_EMAIL"),
        ("/api/v1/auth/apple/link", "post", "409", "APPLE_ALREADY_LINKED"),
        ("/api/v1/auth/apple/link", "post", "409", "APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT"),
        ("/api/v1/auth/apple/unlink", "delete", "400", "APPLE_NOT_LINKED"),
        ("/api/v1/auth/reauthenticate", "post", "400", "INVALID_REAUTHENTICATION_CODE"),
        ("/api/v1/auth/reauthenticate", "post", "409", "ACCOUNT_WITHOUT_PASSWORD"),
        ("/api/v1/auth/reauthenticate", "post", "409", "ACCOUNT_HAS_PASSWORD"),
        ("/api/v1/auth/reauthenticate/code", "post", "409", "ACCOUNT_HAS_PASSWORD"),
        (
            "/api/v1/auth/reauthenticate/code",
            "post",
            "403",
            "REAUTHENTICATION_NEEDS_VERIFIED_EMAIL",
        ),
        ("/api/v1/auth/reauthenticate/code", "post", "502", "REAUTHENTICATION_CODE_NOT_SENT"),
        (
            "/api/v1/auth/reauthenticate/code",
            "post",
            "409",
            "REAUTHENTICATION_EMAIL_UNREACHABLE",
        ),
        ("/api/v1/auth/apple/notifications", "post", "400", "APPLE_NOTIFICATION_INVALID"),
        ("/api/v1/auth/apple/notifications", "post", "503", "APPLE_NOTIFICATION_UNAVAILABLE"),
        ("/api/v1/auth/apple/unlink", "delete", "403", "REAUTHENTICATION_REQUIRED"),
        ("/api/v1/auth/apple/unlink", "delete", "409", "APPLE_ONLY_SIGN_IN_METHOD"),
    ],
)
def test_apple_routes_name_each_error_code_in_openapi(ruta, metodo, estado, codigo):
    """
    Given: El esquema OpenAPI de la app
    When: Se mira una ruta de Apple (ADR-060)
    Then: La respuesta de ese estado nombra el código que devuelve
    """
    respuesta = fastapi_app.openapi()["paths"][ruta][metodo]["responses"][estado]

    assert codigo in respuesta["description"]


def test_apple_callbacks_document_the_form_body():
    """
    Given: El esquema OpenAPI de la app
    When: Se mira la vuelta de Apple
    Then: Declara el cuerpo de formulario (form_post) con sus campos
    """
    cuerpo = fastapi_app.openapi()["paths"]["/api/v1/auth/apple/callback"]["post"]["requestBody"]
    campos = cuerpo["content"]["application/x-www-form-urlencoded"]["schema"]["properties"]

    assert {"code", "id_token", "state", "user", "error"} == set(campos)


def test_apple_unlink_tells_that_failed_revocations_are_retried():
    """
    Given: El esquema OpenAPI de desvincular Apple (con el reintento ya hecho, PR 7a)
    When: Se lee su descripción
    Then: Dice que lo que falla queda en la cola y se reintenta
    """
    descripcion = fastapi_app.openapi()["paths"]["/api/v1/auth/apple/unlink"]["delete"][
        "description"
    ]

    assert "quedan en la cola y se reintentan" in descripcion
    assert "sin reintento" not in descripcion
