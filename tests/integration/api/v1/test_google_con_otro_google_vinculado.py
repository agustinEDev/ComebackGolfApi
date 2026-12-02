"""
Entrar con OTRO Google cuyo correo verificado es el de una cuenta que ya tiene un Google
vinculado (p. ej. un administrador de Google Workspace que vuelve a crear al usuario: un
`sub` nuevo con el mismo correo). Un Google por cuenta (`uq_user_provider`), y nunca se
cambia en silencio (decidido el 2 dic 2026):

  Cuenta verificada con Google A | Entra con | Respuesta
  -------------------------------|-----------|-----------------------------------------
  sí                             | B         | 409 GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE,
                                 |           | sin sesión y A sigue (antes, un 500)
  sí                             | A         | 200, como siempre
"""

from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient

from main import app
from src.config.dependencies import get_google_oauth_service
from src.modules.user.application.ports.google_oauth_service_interface import GoogleUserInfo
from tests.conftest import create_authenticated_user, sql_en_la_bd_de_test

# Con la sesión como la de producción: el choque con el índice único se ve como en PRO
pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("sesion_como_en_produccion")]

CLAVE = "V@l1dP@ss123!"


def _google(email: str, sub: str) -> None:
    """Un Google falso que responde con ese `sub` y ese correo verificado."""
    google = AsyncMock()
    google.exchange_code_for_user_info.return_value = GoogleUserInfo(
        google_user_id=sub,
        email=email,
        first_name="Ana",
        last_name="Lopez",
        email_verified=True,
        picture_url=None,
    )
    app.dependency_overrides[get_google_oauth_service] = lambda: google


async def _entra_con_google(client: AsyncClient, email: str, sub: str):
    """POST /auth/google sin sesión, con ese Google."""
    client.cookies.clear()
    _google(email, sub)
    return await client.post(
        "/api/v1/auth/google",
        json={"authorization_code": "code", "code_verifier": "v" * 43},
    )


async def _subs_vinculados(user_id: str) -> list[str]:
    resultado = await sql_en_la_bd_de_test(
        "select provider_user_id from user_oauth_accounts where user_id = :u", u=user_id
    )
    return [fila[0] for fila in resultado.fetchall()]


async def _cuenta_con_google_a(client: AsyncClient, email: str) -> str:
    """Una cuenta verificada a la que su Google A se vinculó solo, por el correo."""
    datos = await create_authenticated_user(client, email, CLAVE, "Ana", "Lopez")
    r = await _entra_con_google(client, email, "google-sub-a")
    assert r.status_code == 200, r.text
    user_id = datos["user"]["id"]
    assert await _subs_vinculados(user_id) == ["google-sub-a"]
    return user_id


async def test_another_google_with_the_same_email_answers_409(client: AsyncClient):
    """
    Given: Una cuenta verificada con su Google A vinculado
    When: Entra con OTRO Google (B) con el mismo correo verificado
    Then: 409 GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE con su texto fijo, sin cookies de
          sesión, y el vínculo con A intacto
    """
    email = "otro.google@example.com"
    user_id = await _cuenta_con_google_a(client, email)

    r = await _entra_con_google(client, email, "google-sub-b")

    assert r.status_code == 409, r.text
    assert r.json()["error_code"] == "GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE"
    assert "unlink the old Google account" in r.json()["detail"]
    assert "access_token" not in r.cookies
    assert await _subs_vinculados(user_id) == ["google-sub-a"]


async def test_the_linked_google_still_signs_in(client: AsyncClient):
    """
    Given: Una cuenta verificada con su Google A vinculado, y un intento rechazado con B
    When: Entra con A
    Then: 200, como siempre
    """
    email = "mismo.google@example.com"
    await _cuenta_con_google_a(client, email)
    await _entra_con_google(client, email, "google-sub-b")

    r = await _entra_con_google(client, email, "google-sub-a")

    assert r.status_code == 200, r.text


async def test_the_google_route_documents_the_409(client: AsyncClient):
    """
    Given: El esquema OpenAPI de la app
    When: Se mira la ruta del login con Google
    Then: Declara el 409
    """
    respuestas = app.openapi()["paths"]["/api/v1/auth/google"]["post"]["responses"]

    assert "409" in respuestas
