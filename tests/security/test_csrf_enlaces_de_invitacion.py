"""
Entrar con un enlace de invitación escribe: pide el CSRF firmado para quien entra (ADR-066).

| Caso | Petición                                              | Resultado |
|------|-------------------------------------------------------|-----------|
| X1   | Sin `X-CSRF-Token`                                    | 403       |
| X2   | Con el token de otro usuario (cabecera y cookie)      | 403       |
| X3   | Con el suyo                                           | 200       |
| X4   | Entrar con un enlace personal sin `X-CSRF-Token` / con| 403       |
|      | el de otro (ADR-067)                                  |           |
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


async def _partida_con_hueco(client: AsyncClient, ana) -> tuple[str, str]:
    """
    Una partida de Ana con el hueco de Juan, y el token de su enlace. Se prepara sin CSRF
    (los ayudantes del campo no lo mandan): lo que se prueba es ocuparlo.
    """
    os.environ["TEST_CSRF"] = "false"
    from tests.conftest import create_admin_user
    from tests.integration.api.v1.test_quick_match_endpoints import (
        _create_approved_golf_course,
    )

    admin = await create_admin_user(
        client, f"csrf_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Csrf"
    )
    campo = await _create_approved_golf_course(client, admin, ana)
    cabecera = {"X-CSRF-Token": ana["cookies"]["csrf_token"]}
    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(
            "/api/v1/quick-matches",
            json={"golf_course_id": campo, "scoring_format": "STABLEFORD"},
            headers=cabecera,
        )
    ).json()["id"]
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(
        f"/api/v1/quick-matches/{partida}/participants/guest",
        json={
            "first_name": "Juan",
            "last_name": "Pérez",
            "handicap": 18.0,
            "tee_color": "WHITE",
            "tee_gender": "MALE",
            "reserved_for_link": True,
        },
        headers=cabecera,
    )
    hueco = next(p for p in r.json()["participants"] if p["is_guest"])["participant_id"]
    set_auth_cookies(client, ana["cookies"])
    enlace = await client.post(
        "/api/v1/invite-links",
        json={"target_kind": "QUICK_MATCH", "target_id": partida, "personal_for": hueco},
        headers=cabecera,
    )
    os.environ["TEST_CSRF"] = "true"
    return enlace.json()["token"], hueco


async def test_personal_join_without_or_with_other_users_csrf_is_forbidden(client: AsyncClient):
    """
    Given: el enlace personal del hueco de Juan en la partida de Ana, y Bea con sesión
    When: Bea entra sin X-CSRF-Token, y con el de Ana; luego con el suyo
    Then: 403, 403 y 200 (X4)
    """
    ana, bea, _ = await _escena(client)
    token, _ = await _partida_con_hueco(client, ana)
    ruta = f"/api/v1/invite-links/{token}/join"

    set_auth_cookies(client, bea["cookies"])
    sin = await client.post(ruta)
    set_auth_cookies(client, {**bea["cookies"], "csrf_token": ana["cookies"]["csrf_token"]})
    ajeno = await client.post(ruta, headers={"X-CSRF-Token": ana["cookies"]["csrf_token"]})
    set_auth_cookies(client, bea["cookies"])
    suyo = await client.post(ruta, headers={"X-CSRF-Token": bea["cookies"]["csrf_token"]})

    assert (sin.status_code, ajeno.status_code) == (403, 403)
    assert suyo.status_code == 200, suyo.text


async def test_approval_switch_needs_the_creators_csrf(client: AsyncClient):
    """
    Given: Ana con el enlace de su torneo
    When: enciende la aprobación sin X-CSRF-Token, y luego con el suyo
    Then: 403 y 200 (X5)
    """
    ana = await create_authenticated_user(
        client, f"csrf_apr_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Ana", "Csrf"
    )
    cabecera = {"X-CSRF-Token": ana["cookies"]["csrf_token"]}
    inicio = ahora_utc_sin_zona().date() + timedelta(days=30)
    set_auth_cookies(client, ana["cookies"])
    torneo = (
        await client.post(
            "/api/v1/competitions",
            json={
                "name": f"Copa Aprueba {uuid.uuid4().hex[:4]}",
                "start_date": inicio.isoformat(),
                "end_date": inicio.isoformat(),
                "main_country": "ES",
                "play_mode": "HANDICAP",
            },
            headers=cabecera,
        )
    ).json()
    set_auth_cookies(client, ana["cookies"])
    enlace = (
        await client.post(
            "/api/v1/invite-links",
            json={"target_kind": "COMPETITION", "target_id": torneo["id"]},
            headers=cabecera,
        )
    ).json()
    ruta = f"/api/v1/invite-links/{enlace['id']}/approval"

    set_auth_cookies(client, ana["cookies"])
    sin = await client.post(ruta, json={"requires_approval": True})
    set_auth_cookies(client, ana["cookies"])
    con = await client.post(ruta, json={"requires_approval": True}, headers=cabecera)

    assert sin.status_code == 403, sin.text
    assert con.status_code == 200, con.text
