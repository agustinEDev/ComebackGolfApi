"""
Entrar con un enlace de invitación escribe: pide el CSRF firmado para quien entra (ADR-066).

| Caso | Petición                                              | Resultado |
|------|-------------------------------------------------------|-----------|
| X1   | Sin `X-CSRF-Token`                                    | 403       |
| X2   | Con el token de otro usuario (cabecera y cookie)      | 403       |
| X3   | Con el suyo                                           | 200       |
"""

import os
import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient

from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.conftest import create_authenticated_user, set_auth_cookies

pytestmark = pytest.mark.asyncio

CLAVE = "P@ssw0rd123!"


@pytest.fixture(autouse=True)
def con_csrf():
    antes = os.environ.get("TEST_CSRF")
    os.environ["TEST_CSRF"] = "true"
    yield
    if antes is None:
        os.environ.pop("TEST_CSRF", None)
    else:
        os.environ["TEST_CSRF"] = antes


async def _escena(client: AsyncClient):
    ana = await create_authenticated_user(
        client, f"csrf_ana_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Ana", "Csrf"
    )
    bea = await create_authenticated_user(
        client, f"csrf_bea_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Bea", "Csrf"
    )
    inicio = ahora_utc_sin_zona().date() + timedelta(days=30)
    set_auth_cookies(client, ana["cookies"])
    creado = await client.post(
        "/api/v1/competitions",
        json={
            "name": "Copa Csrf",
            "start_date": inicio.isoformat(),
            "end_date": inicio.isoformat(),
            "main_country": "ES",
            "play_mode": "HANDICAP",
        },
        headers={"X-CSRF-Token": ana["cookies"]["csrf_token"]},
    )
    assert creado.status_code == 201, creado.text
    torneo = creado.json()
    set_auth_cookies(client, ana["cookies"])
    enlace = await client.post(
        "/api/v1/invite-links",
        json={"target_kind": "COMPETITION", "target_id": torneo["id"]},
        headers={"X-CSRF-Token": ana["cookies"]["csrf_token"]},
    )
    assert enlace.status_code == 200, enlace.text
    return ana, bea, enlace.json()["token"]


async def test_join_without_csrf_header_is_forbidden(client: AsyncClient):
    """Given: Bea con sesión When: entra sin X-CSRF-Token Then: 403"""
    _ana, bea, token = await _escena(client)
    set_auth_cookies(client, bea["cookies"])

    r = await client.post(f"/api/v1/invite-links/{token}/join")

    assert r.status_code == 403, r.text


async def test_join_with_other_users_csrf_is_forbidden(client: AsyncClient):
    """
    Given: la sesión de Bea con el token CSRF de Ana en la cabecera y en la cookie
    When: entra con el enlace
    Then: 403: el token tiene que estar firmado para quien entra
    """
    ana, bea, token = await _escena(client)
    set_auth_cookies(client, {**bea["cookies"], "csrf_token": ana["cookies"]["csrf_token"]})

    r = await client.post(
        f"/api/v1/invite-links/{token}/join",
        headers={"X-CSRF-Token": ana["cookies"]["csrf_token"]},
    )

    assert r.status_code == 403, r.text


async def test_join_with_own_csrf_works(client: AsyncClient):
    """Given: Bea con su token When: entra Then: 200"""
    _ana, bea, token = await _escena(client)
    set_auth_cookies(client, bea["cookies"])

    r = await client.post(
        f"/api/v1/invite-links/{token}/join",
        headers={"X-CSRF-Token": bea["cookies"]["csrf_token"]},
    )

    assert r.status_code == 200, r.text
