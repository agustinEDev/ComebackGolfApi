"""
Los avisos al móvil entran en la cola con lo que los causa (ADR-063, tabla del 4 dic).

    #   petición                                         | cola
    ----|--------------------------------------------|----------------------------------
    C1  Ana manda una solicitud a Luis (con token)      | una ALERT para Luis, actor Ana
    C2  Ana manda una solicitud a Eva (sin token)       | nada
    C3  la solicitud se rechaza (ya existía)            | nada nuevo: se deshace con ella
    C4  Luis marca Actividad como vista                 | un BADGE para Luis
"""

import pytest
from httpx import AsyncClient

from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.settings import Settings
from tests.ayudas_de_la_cola import hexadecimal
from tests.conftest import create_authenticated_user, set_auth_cookies, sql_en_la_bd_de_test

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "V@l1dP@ss123!"
TOKEN = "a1b2c3d4" * 8


@pytest.fixture(autouse=True)
def push_encendido(monkeypatch):
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))


async def _persona(client: AsyncClient, email: str, con_token: bool) -> dict:
    persona = await create_authenticated_user(client, email, CLAVE, "Ana", "Golf")
    if con_token:
        set_auth_cookies(client, persona["cookies"])
        r = await client.put(
            "/api/v1/users/me/push-token",
            json={"platform": "IOS", "token": hexadecimal(email)},
        )
        assert r.status_code == 204, r.text
    return persona


async def _cola() -> list[tuple]:
    resultado = await sql_en_la_bd_de_test(
        "select user_id, kind, reason, actor_id from push_outbox order by created_at, kind"
    )
    return [(f[0].strip(), f[1], f[2], f[3]) for f in resultado.fetchall()]


async def _solicitud(client: AsyncClient, de: dict, a: dict):
    set_auth_cookies(client, de["cookies"])
    return await client.post("/api/v1/friends/requests", json={"addressee_id": a["user"]["id"]})


async def test_friend_request_queues_an_alert_for_the_addressee(client: AsyncClient):
    """
    C1-C3. Given Ana, Luis con token y Eva sin token
    When: Ana manda una solicitud a Luis, otra a Eva y repite la de Luis
    Then: Solo una ALERT, para Luis y con Ana de actor; la repetida (409) no deja nada
    """
    ana = await _persona(client, "ana-cola@example.com", con_token=False)
    luis = await _persona(client, "luis-cola@example.com", con_token=True)
    eva = await _persona(client, "eva-cola@example.com", con_token=False)

    assert (await _solicitud(client, ana, luis)).status_code == 201
    assert (await _solicitud(client, ana, eva)).status_code == 201
    assert (await _solicitud(client, ana, luis)).status_code == 409

    assert await _cola() == [
        (luis["user"]["id"], "ALERT", "FRIEND_REQUEST", ana["user"]["id"]),
    ]


async def test_marking_activity_as_seen_queues_a_badge(client: AsyncClient):
    """C4. Given Luis con token / When marca Actividad como vista / Then un BADGE para él."""
    luis = await _persona(client, "luis-visto@example.com", con_token=True)
    set_auth_cookies(client, luis["cookies"])

    r = await client.put("/api/v1/users/me/feed/seen")

    assert r.status_code == 204, r.text
    assert await _cola() == [(luis["user"]["id"], "BADGE", None, None)]
