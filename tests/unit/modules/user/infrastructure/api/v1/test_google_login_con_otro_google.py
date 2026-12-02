"""
La respuesta de `POST /auth/google` cuando la cuenta ya tiene otro Google vinculado:
409 con su código y un texto fijo que dice cómo cambiarlo, también sin contraseña.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.config.dependencies import get_google_login_use_case
from src.modules.user.application.use_cases.google_login_use_case import (
    GoogleAccountLinkedToAnotherGoogleError,
)
from src.modules.user.infrastructure.api.v1.google_auth_routes import router

TEXTO = (
    "This account is already linked to another Google account. Sign in with your email "
    "and password, unlink the old Google account from your profile, then link this one. "
    'If you have no password, create one with "Forgot password".'
)


class _RechazaPorOtroGoogle:
    """Un caso de uso que siempre da el rechazo, con un mensaje que nunca debe salir."""

    async def execute(self, _request):
        raise GoogleAccountLinkedToAnotherGoogleError("internal message")


def _cliente() -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/auth")
    app.dependency_overrides[get_google_login_use_case] = _RechazaPorOtroGoogle
    return TestClient(app)


def test_google_login_with_account_linked_to_another_google_returns_409_with_fixed_text():
    """
    Given: El caso de uso rechaza porque la cuenta ya tiene otro Google
    When: POST /auth/google
    Then: 409, error_code GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE y el texto fijo, que
          dice cómo crear la contraseña a quien no la tiene; nunca el de la excepción
    """
    respuesta = _cliente().post(
        "/api/v1/auth/google", json={"authorization_code": "c", "code_verifier": "v" * 43}
    )

    assert respuesta.status_code == 409
    assert respuesta.json() == {
        "detail": TEXTO,
        "error_code": "GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE",
    }
