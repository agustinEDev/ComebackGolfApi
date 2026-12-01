"""
PKCE en el login y en vincular Google, por la API (FE-02, fase 3 del plan a 9).

El `code_verifier` del cuerpo, obligatorio desde la 2.58.0, llega al canje del código;
sin él o mal formado, 422 sin gastar el código (sin él: `test_sesion_solo_por_cookie`).
"""

from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient

from main import app
from src.config.dependencies import get_google_oauth_service
from src.modules.user.application.ports.google_oauth_service_interface import GoogleUserInfo
from tests.conftest import create_authenticated_user, set_auth_cookies, sql_en_la_bd_de_test

pytestmark = pytest.mark.asyncio

VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
CLAVE = "V@l1dP@ss123!"


@pytest.fixture(autouse=True)
def sin_google_de_verdad():
    """Quita el doble de Google al acabar cada test."""
    yield
    app.dependency_overrides.pop(get_google_oauth_service, None)


def _google(email: str) -> AsyncMock:
    """Un Google falso que responde con ese correo verificado."""
    google = AsyncMock()
    google.exchange_code_for_user_info.return_value = GoogleUserInfo(
        google_user_id=f"google-{email}",
        email=email,
        first_name="Ana",
        last_name="Lopez",
        email_verified=True,
        picture_url=None,
    )
    app.dependency_overrides[get_google_oauth_service] = lambda: google
    return google


async def _login(client: AsyncClient, **cuerpo):
    """POST /auth/google con el código y lo que se añada al cuerpo."""
    return await client.post(
        "/api/v1/auth/google",
        json={"authorization_code": "code", **cuerpo},
        headers={"X-Test-Client-ID": "pkce"},
    )


async def test_login_pasa_el_verifier_al_canje(client: AsyncClient):
    """
    Given: Un login con Google con su code_verifier
    When: Se canjea el código
    Then: Entra, y el canje recibe el verifier
    """
    google = _google("pkce-login@gmail.com")

    r = await _login(client, code_verifier=VERIFIER)

    assert r.status_code == 200, r.text
    google.exchange_code_for_user_info.assert_awaited_once_with(
        "code", code_verifier=VERIFIER, from_app=False
    )


async def test_login_con_un_verifier_mal_formado_da_422_sin_canjear(client: AsyncClient):
    """
    Given: Un login con un code_verifier demasiado corto
    When: Llega a la API
    Then: 422, y el código de Google no se gasta
    """
    google = _google("pkce-malo@gmail.com")

    r = await _login(client, code_verifier="corto")

    assert r.status_code == 422
    google.exchange_code_for_user_info.assert_not_awaited()


async def test_vincular_pasa_el_verifier_al_canje(client: AsyncClient):
    """
    Given: Una cuenta verificada que acaba de escribir su contraseña
    When: Vincula Google con code_verifier
    Then: 200, y el canje recibe el verifier
    """
    email = "pkce-vincula@example.com"
    datos = await create_authenticated_user(client, email, CLAVE, "Ana", "Lopez")
    await sql_en_la_bd_de_test("update users set email_verified = true where email = :e", e=email)
    google = _google(email)
    set_auth_cookies(client, datos["cookies"])
    csrf = {"X-CSRF-Token": client.cookies.get("csrf_token", "")}
    r = await client.post("/api/v1/auth/reauthenticate", json={"password": CLAVE}, headers=csrf)
    assert r.status_code == 200, r.text

    r = await client.post(
        "/api/v1/auth/google/link",
        json={"authorization_code": "code", "code_verifier": VERIFIER},
        headers=csrf,
    )

    assert r.status_code == 200, r.text
    google.exchange_code_for_user_info.assert_awaited_once_with(
        "code", code_verifier=VERIFIER, from_app=False
    )


# --- La vuelta de la app de las tiendas (ADR-058) ---


@pytest.mark.parametrize("from_app", [True, False])
async def test_r6_login_pasa_al_canje_si_el_codigo_se_pidio_desde_la_app(
    client: AsyncClient, from_app: bool
):
    """
    Given: Un login con Google que dice si viene de la app
    When: Se canjea el código
    Then: Entra, y el canje recibe ese mismo sí o no
    """
    google = _google(f"pkce-app-{from_app}@gmail.com".lower())

    r = await _login(client, code_verifier=VERIFIER, from_app=from_app)

    assert r.status_code == 200, r.text
    google.exchange_code_for_user_info.assert_awaited_once_with(
        "code", code_verifier=VERIFIER, from_app=from_app
    )


@pytest.mark.parametrize("valor", ["true", 1, "https://atacante.example/cb", None, ["x"]])
async def test_r7_login_con_un_from_app_que_no_es_booleano_da_422_sin_canjear(
    client: AsyncClient, valor
):
    """
    Given: Un login con `from_app` que no es un booleano (texto, número, una URL)
    When: Llega a la API
    Then: 422 y Google no recibe nada: del cliente solo vale un sí o un no
    """
    google = _google("pkce-app-raro@gmail.com")

    r = await _login(client, code_verifier=VERIFIER, from_app=valor)

    assert r.status_code == 422
    google.exchange_code_for_user_info.assert_not_awaited()


async def test_r6_vincular_pasa_al_canje_que_el_codigo_se_pidio_desde_la_app(
    client: AsyncClient,
):
    """
    Given: Una cuenta verificada que acaba de escribir su contraseña, en la app
    When: Vincula Google con from_app
    Then: 200, y el canje recibe que viene de la app
    """
    email = "pkce-vincula-app@example.com"
    datos = await create_authenticated_user(client, email, CLAVE, "Ana", "Lopez")
    await sql_en_la_bd_de_test("update users set email_verified = true where email = :e", e=email)
    google = _google(email)
    set_auth_cookies(client, datos["cookies"])
    csrf = {"X-CSRF-Token": client.cookies.get("csrf_token", "")}
    r = await client.post("/api/v1/auth/reauthenticate", json={"password": CLAVE}, headers=csrf)
    assert r.status_code == 200, r.text

    r = await client.post(
        "/api/v1/auth/google/link",
        json={"authorization_code": "code", "code_verifier": VERIFIER, "from_app": True},
        headers=csrf,
    )

    assert r.status_code == 200, r.text
    google.exchange_code_for_user_info.assert_awaited_once_with(
        "code", code_verifier=VERIFIER, from_app=True
    )
