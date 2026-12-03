"""
PUT y DELETE /api/v1/users/me/push-token (ADR-063). La tabla aprobada (3 dic 2026):

    #   caso                                                    | resultado
    ----|-----------------------------------------------------|------------------------------
    1   PUT con sesión                                          | 204; el token es del
                                                                |   dispositivo del `did`
    1b  con una cookie de dispositivo de otro                   | manda el `did`, no la cookie
    1c  con un dispositivo en el cuerpo                         | 422: no se acepta
    2   segundo PUT del mismo dispositivo                       | sustituye
    3   el mismo token desde otra cuenta                        | se mueve
    4   plataforma desconocida, token vacío o de 1025           | 422, sin el token
    5   sin sesión / con los avisos apagados                    | 401 / 404
    5b  una plataforma sin su proveedor configurado             | 422, en inglés
    6   DELETE                                                  | 204, también sin token
    7-8 cierres de sesión: en test_push_token_al_cerrar_sesion.py
    9   el token en una respuesta                               | nunca
"""

import jwt
import pytest
from httpx import AsyncClient

from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.settings import Settings, settings
from tests.conftest import create_authenticated_user, set_auth_cookies, sql_en_la_bd_de_test

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

RUTA = "/api/v1/users/me/push-token"
CLAVE = "V@l1dP@ss123!"
TOKEN = "a1b2c3d4" * 8
OTRO = "f0e1d2c3" * 8


AMBAS = ConfiguracionDePush(apns=True, fcm=True)


@pytest.fixture(autouse=True)
def push_encendido(monkeypatch):
    """Los avisos encendidos (APNs y FCM), salvo donde el test los cambia."""
    monkeypatch.setattr(Settings, "PUSH", AMBAS)


def _did(cookies: dict) -> str:
    return jwt.decode(
        cookies["access_token"], settings.SECRET_KEY, algorithms=[settings.ALGORITHM]
    )["did"]


async def _tokens() -> list[tuple]:
    resultado = await sql_en_la_bd_de_test(
        "select device_id, platform, token, apns_environment from push_tokens order by token"
    )
    return [tuple(f) for f in resultado.fetchall()]


async def _persona(client: AsyncClient, email: str) -> dict:
    return await create_authenticated_user(client, email, CLAVE, "Ana", "Golf")


async def _pon(client: AsyncClient, quien: dict, token: str = TOKEN, **cuerpo):
    set_auth_cookies(client, quien["cookies"])
    return await client.put(RUTA, json={"platform": "IOS", "token": token, **cuerpo})


async def test_put_with_session_stores_token_for_session_device(client: AsyncClient):
    """
    1. Given: Ana con sesión
    When: PUT con su token de iOS
    Then: 204 sin cuerpo, y el token es del dispositivo de su sesión, de producción
    """
    ana = await _persona(client, "push1@example.com")

    r = await _pon(client, ana)

    assert r.status_code == 204, r.text
    assert r.content == b""
    assert await _tokens() == [(_did(ana["cookies"]), "IOS", TOKEN, "production")]


async def test_put_ignores_device_cookie_and_uses_access_token_device(client: AsyncClient):
    """
    1b. Given: Ana con sesión y una cookie de dispositivo que apunta al de Luis
    When: PUT con su token
    Then: El token es del dispositivo de SU acceso; el de Luis no tiene
    """
    ana = await _persona(client, "push1b_a@example.com")
    luis = await _persona(client, "push1b_l@example.com")
    set_auth_cookies(client, {**ana["cookies"], "device_id": _did(luis["cookies"])})

    r = await client.put(RUTA, json={"platform": "IOS", "token": TOKEN})

    assert r.status_code == 204, r.text
    assert [f[0] for f in await _tokens()] == [_did(ana["cookies"])]


async def test_put_with_device_in_body_is_rejected(client: AsyncClient):
    """
    1c. Given: Ana con sesión
    When: PUT con un `device_id` en el cuerpo
    Then: 422 y nada guardado: el dispositivo no se elige desde fuera
    """
    ana = await _persona(client, "push1c@example.com")

    r = await _pon(client, ana, device_id="00000000-0000-0000-0000-000000000000")

    assert r.status_code == 422, r.text
    assert await _tokens() == []


async def test_put_twice_same_device_replaces_token(client: AsyncClient):
    """
    2. Given: Ana con un token guardado
    When: Manda otro desde el mismo dispositivo (Android ahora)
    Then: Solo queda el nuevo
    """
    ana = await _persona(client, "push2@example.com")
    await _pon(client, ana)

    r = await _pon(client, ana, OTRO, platform="ANDROID")

    assert r.status_code == 204, r.text
    assert await _tokens() == [(_did(ana["cookies"]), "ANDROID", OTRO, None)]


async def test_put_same_token_from_other_account_moves_it(client: AsyncClient):
    """
    3. Given: El token guardado para el teléfono de Ana
    When: En ese teléfono entra Luis y la app manda el mismo token
    Then: Es solo de Luis
    """
    ana = await _persona(client, "push3_a@example.com")
    luis = await _persona(client, "push3_l@example.com")
    await _pon(client, ana)

    r = await _pon(client, luis)

    assert r.status_code == 204, r.text
    assert [f[0] for f in await _tokens()] == [_did(luis["cookies"])]


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"platform": "WEB", "token": TOKEN},
        {"platform": "IOS", "token": ""},
        {"platform": "ANDROID", "token": "x" * 1025},
        {"platform": "IOS", "token": TOKEN + " con espacios"},
        {"platform": "ANDROID", "token": TOKEN, "apns_environment": "production"},
        {"platform": "IOS", "token": TOKEN, "apns_environment": "development"},
        {"token": TOKEN},
    ],
)
async def test_put_with_invalid_body_returns_422_without_the_token(client: AsyncClient, cuerpo):
    """
    4 y 9. Given: Ana con sesión
    When: PUT con una plataforma desconocida, un token vacío, de 1025, con espacios,
          un entorno que no toca o sin plataforma
    Then: 422, nada guardado, y la respuesta no repite el token
    """
    ana = await _persona(client, f"push4_{len(str(cuerpo))}@example.com")
    set_auth_cookies(client, ana["cookies"])

    r = await client.put(RUTA, json=cuerpo)

    assert r.status_code == 422, r.text
    assert await _tokens() == []
    if cuerpo.get("token"):
        assert cuerpo["token"] not in r.text
        assert TOKEN not in r.text


async def test_put_with_non_json_body_returns_422(client: AsyncClient):
    """
    4. Given: Ana con sesión
    When: PUT con un cuerpo que no es JSON
    Then: 422
    """
    ana = await _persona(client, "push4j@example.com")
    set_auth_cookies(client, ana["cookies"])

    r = await client.put(RUTA, content=b"no es json", headers={"Content-Type": "application/json"})

    assert r.status_code == 422, r.text


async def test_put_with_deeply_nested_json_returns_422(client: AsyncClient):
    """
    4. Given: Ana con sesión
    When: PUT con un JSON anidado 100.000 veces (revienta la pila del analizador)
    Then: 422, nunca un 500
    """
    ana = await _persona(client, "push4n@example.com")
    set_auth_cookies(client, ana["cookies"])

    r = await client.put(
        RUTA,
        content=("[" * 100_000 + "]" * 100_000).encode(),
        headers={"Content-Type": "application/json"},
    )

    assert r.status_code == 422, r.text


async def test_put_without_session_returns_401(client: AsyncClient):
    """
    5. Given: Sin sesión
    When: PUT
    Then: 401
    """
    client.cookies.clear()

    r = await client.put(RUTA, json={"platform": "IOS", "token": TOKEN})

    assert r.status_code == 401


async def test_routes_with_push_off_return_404(client: AsyncClient, monkeypatch):
    """
    5. Given: Los avisos apagados (sin APNs ni FCM) y Ana con sesión
    When: PUT y DELETE
    Then: 404 los dos, y nada guardado
    """
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush())
    ana = await _persona(client, "push5@example.com")

    assert (await _pon(client, ana)).status_code == 404
    assert (await client.delete(RUTA)).status_code == 404
    assert await _tokens() == []


@pytest.mark.parametrize(
    ("solo", "plataforma"),
    [
        (ConfiguracionDePush(fcm=True), "IOS"),
        (ConfiguracionDePush(apns=True), "ANDROID"),
    ],
)
async def test_put_for_platform_without_provider_returns_422(
    client: AsyncClient, monkeypatch, solo, plataforma
):
    """
    5b. Given: Solo el proveedor de la otra plataforma configurado
    When: PUT con un token de esta
    Then: 422 con el mensaje en inglés, y nada guardado
    """
    monkeypatch.setattr(Settings, "PUSH", solo)
    ana = await _persona(client, f"push5b_{plataforma}@example.com")

    r = await _pon(client, ana, platform=plataforma)

    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "Push notifications are not available for this platform."
    assert await _tokens() == []


async def test_put_with_invalid_token_says_so_in_english(client: AsyncClient):
    """
    10. Given: Ana con sesión
    When: PUT de Android con entorno de APNs (lo rechaza el dominio)
    Then: 422 con el mensaje en inglés
    """
    ana = await _persona(client, "push10@example.com")

    r = await _pon(client, ana, platform="ANDROID", apns_environment="production")

    assert r.json()["detail"] == "Invalid push token, platform or APNs environment."


async def test_delete_removes_token_and_is_204_without_one(client: AsyncClient):
    """
    6. Given: Ana con un token
    When: DELETE dos veces
    Then: 204 las dos, y sin token
    """
    ana = await _persona(client, "push6@example.com")
    await _pon(client, ana)

    primero = await client.delete(RUTA)
    segundo = await client.delete(RUTA)

    assert (primero.status_code, segundo.status_code) == (204, 204)
    assert await _tokens() == []


async def test_delete_without_session_returns_401(client: AsyncClient):
    """
    6. Given: Sin sesión
    When: DELETE
    Then: 401
    """
    client.cookies.clear()

    assert (await client.delete(RUTA)).status_code == 401
