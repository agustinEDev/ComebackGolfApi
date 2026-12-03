"""
Seguridad de las rutas del token de avisos (ADR-063, casos 5 y 9 de la tabla).

- Sin token CSRF, la escritura se rechaza (403), también el DELETE.
- El token nunca se escribe en un log, ni al guardarlo ni al rechazarlo.
"""

import logging
import os

import pytest
from fastapi import status
from httpx import AsyncClient

from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.csrf_config import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from src.config.settings import Settings

pytestmark = pytest.mark.asyncio

RUTA = "/api/v1/users/me/push-token"
PASS = "SecurePassword123!"
TOKEN = "e5f6a7b8" * 8


@pytest.fixture(scope="module", autouse=True)
def con_csrf():
    """La validación CSRF encendida para este módulo (como `test_csrf_protection`)."""
    antes = os.environ.get("TEST_CSRF")
    os.environ["TEST_CSRF"] = "true"
    yield
    if antes is None:
        os.environ.pop("TEST_CSRF", None)
    else:
        os.environ["TEST_CSRF"] = antes


@pytest.fixture(autouse=True)
def push_encendido(monkeypatch):
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(fcm_service_account_json="{}"))


async def _entra(client: AsyncClient, email: str) -> str:
    """Registra y entra; devuelve su token CSRF firmado."""
    alta = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": PASS,
            "first_name": "Push",
            "last_name": "Seguro",
            "accept_terms": True,
        },
    )
    assert alta.status_code == status.HTTP_201_CREATED, alta.text
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": PASS})
    assert login.status_code == status.HTTP_200_OK, login.text
    return login.json()["csrf_token"]


def _es_rechazo_csrf(respuesta) -> bool:
    return (
        respuesta.status_code == status.HTTP_403_FORBIDDEN
        and respuesta.json().get("error_code") == "CSRF_VALIDATION_FAILED"
    )


async def test_put_push_token_without_csrf_is_rejected(client: AsyncClient):
    """
    Given: Una sesión sin token CSRF en la petición
    When: PUT del token de avisos
    Then: 403 CSRF
    """
    await _entra(client, "push_csrf_put@example.com")
    client.cookies.delete(CSRF_COOKIE_NAME)

    r = await client.put(RUTA, json={"platform": "ANDROID", "token": TOKEN})

    assert _es_rechazo_csrf(r), r.text


async def test_delete_push_token_without_csrf_is_rejected(client: AsyncClient):
    """
    Given: Una sesión sin token CSRF en la petición
    When: DELETE del token de avisos
    Then: 403 CSRF
    """
    await _entra(client, "push_csrf_del@example.com")
    client.cookies.delete(CSRF_COOKIE_NAME)

    assert _es_rechazo_csrf(await client.delete(RUTA))


async def test_put_push_token_with_csrf_passes(client: AsyncClient):
    """
    Given: Una sesión con su token CSRF firmado
    When: PUT del token de avisos
    Then: 204
    """
    csrf = await _entra(client, "push_csrf_ok@example.com")
    client.cookies.set(CSRF_COOKIE_NAME, csrf)

    r = await client.put(
        RUTA, json={"platform": "ANDROID", "token": TOKEN}, headers={CSRF_HEADER_NAME: csrf}
    )

    assert r.status_code == status.HTTP_204_NO_CONTENT, r.text


async def test_push_token_is_never_logged(client: AsyncClient, caplog):
    """
    Given: Una sesión con CSRF
    When: Guarda un token, manda uno que no vale y lo quita
    Then: Ningún log lleva el token
    """
    csrf = await _entra(client, "push_log@example.com")
    client.cookies.set(CSRF_COOKIE_NAME, csrf)
    cabeceras = {CSRF_HEADER_NAME: csrf}
    caplog.set_level(logging.DEBUG)

    await client.put(RUTA, json={"platform": "ANDROID", "token": TOKEN}, headers=cabeceras)
    await client.put(
        RUTA,
        json={"platform": "ANDROID", "token": TOKEN, "apns_environment": "sandbox"},
        headers=cabeceras,
    )
    await client.put(RUTA, json={"platform": "ANDROID", "token": TOKEN + " x"}, headers=cabeceras)
    await client.delete(RUTA, headers=cabeceras)

    assert TOKEN not in caplog.text
