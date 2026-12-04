"""
El idioma de la web al darse de alta con Google o Apple, de punta a punta (ADR-064), con
proveedores falsos (nada sale a la red):

    #   caso                                                     | resultado
    ----|------------------------------------------------------|---------------------------
    G1  alta con Google y `language: en`                       | la cuenta, en inglés
    G2  alta con Google y un idioma raro                       | 200, sin idioma
    A1  alta con Apple (ticket) y `language: en-GB`            | la cuenta, en inglés
    G3  Google se queda una cuenta sin verificar (en español   | en inglés y sin la zona de
        y con zona) con `language: en`                         |   quien la creó
"""

from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient

from main import app
from src.config.dependencies import (
    get_apple_sign_in_service,
    get_cifrado_de_secretos,
    get_google_oauth_service,
)
from src.config.rate_limit import limiter
from src.config.settings import settings
from src.modules.user.application.ports.google_oauth_service_interface import GoogleUserInfo
from tests.conftest import create_authenticated_user, sql_en_la_bd_de_test
from tests.unit.modules.user.apple_de_prueba import NONCE, AppleFalso, cifrado

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _idioma(email: str):
    resultado = await sql_en_la_bd_de_test(
        "select language, time_zone from users where email = :e", e=email
    )
    return tuple(resultado.one())


@pytest.fixture
def google():
    falso = AsyncMock()
    falso.exchange_code_for_user_info.return_value = GoogleUserInfo(
        google_user_id="g-idioma",
        email="idioma.google@example.com",
        first_name="Ana",
        last_name="Lopez",
        email_verified=True,
        picture_url=None,
    )
    app.dependency_overrides[get_google_oauth_service] = lambda: falso
    yield falso
    app.dependency_overrides.pop(get_google_oauth_service, None)


@pytest.fixture
def apple(monkeypatch):
    falso = AppleFalso()
    monkeypatch.setattr(type(settings), "apple_habilitado", property(lambda s: True))
    app.dependency_overrides[get_apple_sign_in_service] = lambda: falso
    app.dependency_overrides[get_cifrado_de_secretos] = cifrado
    limiter.reset()
    yield falso
    app.dependency_overrides.pop(get_apple_sign_in_service, None)
    app.dependency_overrides.pop(get_cifrado_de_secretos, None)
    limiter.reset()


@pytest.mark.parametrize(("enviado", "guardado"), [("en", "en"), ("tlh", None)])
async def test_google_sign_up_stores_the_web_language(
    client: AsyncClient, google, enviado, guardado
):
    """
    G1-G2. Given: Nadie con el correo que da Google
    When: Entra con Google y la web en ese idioma
    Then: 200, cuenta nueva con ese idioma (o sin él, si no se entiende) y sin zona
    """
    r = await client.post(
        "/api/v1/auth/google",
        json={"authorization_code": "c", "code_verifier": "v" * 43, "language": enviado},
    )

    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is True
    assert r.json()["user"]["language"] == guardado
    assert await _idioma("idioma.google@example.com") == (guardado, None)


async def test_apple_sign_up_with_ticket_stores_the_web_language(client: AsyncClient, apple):
    """
    A1. Given: Nadie con el correo que da Apple
    When: Apple vuelve y la web manda el ticket con `language: en-GB`
    Then: 200, cuenta nueva en inglés
    """
    vuelta = await client.post(
        "/api/v1/auth/apple/callback", data={"code": "code-1", "state": "login:" + "b" * 32}
    )
    assert vuelta.status_code == 303, vuelta.text
    ticket = vuelta.headers["location"].split("ticket=", 1)[1].split("&", 1)[0]

    r = await client.post(
        "/api/v1/auth/apple", json={"ticket": ticket, "nonce": NONCE, "language": "en-GB"}
    )

    assert r.status_code == 200, r.text
    assert r.json()["user"]["language"] == "en"
    assert await _idioma(apple.email) == ("en", None)


async def test_google_claiming_an_unverified_account_resets_its_preferences(
    client: AsyncClient, google
):
    """
    G3. Given: Una cuenta SIN verificar con el correo que da Google, creada por otro con la
        web en español y la zona de México
    When: Entra con Google (correo verificado) y la web en inglés
    Then: 200 con la misma cuenta, ahora en inglés y sin la zona de quien la creó
    """
    otra = await create_authenticated_user(
        client, "idioma.google@example.com", "V@l1dP@ss123!", "Otra", "Persona", verificar=False
    )
    await sql_en_la_bd_de_test(
        "update users set language = 'es', time_zone = 'America/Mexico_City' where id = :id",
        id=otra["user"]["id"],
    )
    client.cookies.clear()

    r = await client.post(
        "/api/v1/auth/google",
        json={"authorization_code": "c", "code_verifier": "v" * 43, "language": "en"},
    )

    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is False
    assert r.json()["user"]["id"] == otra["user"]["id"]
    assert await _idioma("idioma.google@example.com") == ("en", None)
