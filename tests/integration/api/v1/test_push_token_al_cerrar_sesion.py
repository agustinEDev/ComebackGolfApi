"""
El token de avisos se va con la sesión, por las rutas (ADR-063, casos 7 y 8).

    #   cierre                                    | token
    ----|-----------------------------------------|----------------------------------
    7   cerrar sesión / revocar el dispositivo    | sin token
    8   cambiar la contraseña                     | sin ninguno de la cuenta
"""

import pytest
from httpx import AsyncClient

from tests.conftest import set_auth_cookies
from tests.integration.api.v1.test_push_token_endpoints import (
    CLAVE,
    OTRO,
    _did,
    _persona,
    _pon,
    _tokens,
    push_encendido,  # noqa: F401 - la fixture autouse, también aquí
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_logout_removes_device_token(client: AsyncClient):
    """
    7. Given: Ana con un token
    When: Cierra sesión
    Then: Sin token
    """
    ana = await _persona(client, "push7@example.com")
    await _pon(client, ana)

    r = await client.post("/api/v1/auth/logout", json={})

    assert r.status_code == 200, r.text
    assert await _tokens() == []


async def test_revoking_device_removes_its_token(client: AsyncClient):
    """
    7. Given: Ana con token en el teléfono y una sesión en el ordenador
    When: Revoca el teléfono desde el ordenador
    Then: El teléfono se queda sin token
    """
    telefono = await _persona(client, "push7r@example.com")
    await _pon(client, telefono)
    ordenador = await client.post(
        "/api/v1/auth/login",
        json={"email": "push7r@example.com", "password": CLAVE},
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/130.0"},
    )
    assert ordenador.status_code == 200, ordenador.text

    r = await client.delete(f"/api/v1/users/me/devices/{_did(telefono['cookies'])}")

    assert r.status_code == 200, r.text
    assert await _tokens() == []


async def test_password_change_removes_every_token_of_the_account(client: AsyncClient):
    """
    8. Given: Ana con un token y Luis con otro
    When: Ana cambia la contraseña
    Then: Ana sin token; Luis conserva el suyo
    """
    ana = await _persona(client, "push8a@example.com")
    luis = await _persona(client, "push8l@example.com")
    await _pon(client, luis, OTRO)
    await _pon(client, ana)

    r = await client.patch(
        "/api/v1/users/security",
        json={
            "current_password": CLAVE,
            "new_password": "N3wS3cur3P@ss!",
            "confirm_password": "N3wS3cur3P@ss!",
        },
    )

    assert r.status_code == 200, r.text
    assert [f[2] for f in await _tokens()] == [OTRO]


async def test_put_with_the_new_session_after_password_change_is_stored(client: AsyncClient):
    """
    1 y 8. Given: Ana cambia la contraseña (se cierran las sesiones de sus dispositivos y
           el suyo recibe una sesión nueva)
    When: La app vuelve a mandar su token con la sesión nueva
    Then: 204 y queda guardado: su acceso se emitió después del cierre (sin pasar el `iat`
          del acceso, se rechazaría como uno de antes)
    """
    ana = await _persona(client, "push8n@example.com")
    set_auth_cookies(client, ana["cookies"])
    cambio = await client.patch(
        "/api/v1/users/security",
        json={
            "current_password": CLAVE,
            "new_password": "N3wS3cur3P@ss!",
            "confirm_password": "N3wS3cur3P@ss!",
        },
    )
    assert cambio.status_code == 200, cambio.text
    assert cambio.cookies.get("access_token") not in (None, ana["cookies"]["access_token"])
    nueva = {**ana, "cookies": {**ana["cookies"], **dict(cambio.cookies)}}

    r = await _pon(client, nueva)

    assert r.status_code == 204, r.text
    assert len(await _tokens()) == 1
