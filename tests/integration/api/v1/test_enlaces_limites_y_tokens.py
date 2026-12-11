"""
Los límites de los enlaces cuentan por usuario, no por enlace, y un token de más nunca
da 422 ni vuelve en un error (pasada en el Kind, 11 dic 2026; ADR-066).

| Caso | Situación                                                  | Resultado                     |
|------|------------------------------------------------------------|-------------------------------|
| L1   | 11 «sacar otro» encadenando el id que devuelve cada uno    | 429 en el 11.º                |
| L2   | 11 cambios de la aprobación repartidos en 6 enlaces        | 429 en el 11.º                |
| L3   | 31 vistas previas de tokens distintos con sesión           | 429 en la 31.ª                |
| T1   | Tarjeta con un token de 65, 70 y 200 caracteres            | 200, la genérica              |
| T2   | Vista, entrar y ocupar con un token de más de 64           | 404 INVITE_LINK_NOT_FOUND, sin|
|      |                                                            | el token en la respuesta      |
"""

import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import set_auth_cookies, sql_en_la_bd_de_test
from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import (
    ENLACES,
    _enlace,
    _persona,
    _torneo,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


class TestLimitesPorUsuario:
    async def test_chaining_rotations_hits_the_per_user_limit(self, client: AsyncClient):
        """L1. Given el enlace de Ana / When saca otro 11 veces encadenando ids / Then 429."""
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])

        codigos = []
        actual = enlace["id"]
        for _ in range(11):
            set_auth_cookies(client, ana["cookies"])
            r = await client.post(f"{ENLACES}/{actual}/rotate")
            codigos.append(r.status_code)
            if r.status_code == 200:
                actual = r.json()["id"]

        assert codigos == [200] * 10 + [429]

    async def test_approval_across_links_hits_the_per_user_limit(self, client: AsyncClient):
        """
        L2. Given el enlace de Ana y 5 anulados más de su torneo
        When: apaga la aprobación 11 veces repartidas entre los 6
        Then: 429 en la 11.ª: cuenta por usuario, no por enlace
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        vivo = await _enlace(client, ana, "COMPETITION", torneo["id"])
        enlaces = [vivo["id"]]
        for _ in range(5):
            enlace_id = str(uuid.uuid4())
            await sql_en_la_bd_de_test(
                "insert into invite_links (id, target_kind, target_id, created_by, created_at, "
                "revoked_at) values (:id, 'COMPETITION', :t, :u, now(), now())",
                id=enlace_id,
                t=torneo["id"],
                u=ana["user"]["id"],
            )
            enlaces.append(enlace_id)

        codigos = []
        for i in range(11):
            set_auth_cookies(client, ana["cookies"])
            r = await client.post(
                f"{ENLACES}/{enlaces[i % 6]}/approval", json={"requires_approval": False}
            )
            codigos.append(r.status_code)

        assert codigos == [200] * 10 + [429]

    async def test_previews_of_many_tokens_share_the_per_user_limit(self, client: AsyncClient):
        """
        L3. Given Bea con sesión
        When: pide 31 vistas previas de tokens distintos (todos malos)
        Then: 404 las 30 primeras y 429 la 31.ª: el límite es suyo, no de cada token
        """
        bea = await _persona(client, "Bea")

        codigos = []
        for i in range(31):
            set_auth_cookies(client, bea["cookies"])
            r = await client.get(f"{ENLACES}/AAAA{i:04d}.BBBB")
            codigos.append(r.status_code)

        assert codigos == [404] * 30 + [429]


class TestTokensDeMas:
    @pytest.mark.parametrize("largo", [65, 70, 200])
    async def test_card_with_a_too_long_token_is_the_generic_card(self, client, largo):
        """T1. Given un token de más de 64 / When la tarjeta / Then 200, la genérica, sin él."""
        token = "x" * largo

        r = await client.get(f"{ENLACES}/{token}/card")

        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/html")
        assert token not in r.text
        assert "og:title" in r.text

    @pytest.mark.parametrize("ruta", ["", "/join", "/claim"])
    async def test_too_long_token_is_not_found_and_never_echoed(self, client, ruta):
        """
        T2. Given un token de 70 caracteres
        When: la vista previa, entrar u ocupar (con sesión)
        Then: 404 INVITE_LINK_NOT_FOUND, como un token malo, y sin el token en la respuesta
        """
        bea = await _persona(client, "Bea")
        token = "y" * 70
        set_auth_cookies(client, bea["cookies"])

        if ruta:
            cuerpo = {"participant_id": str(uuid.uuid4())} if ruta == "/claim" else None
            r = await client.post(f"{ENLACES}/{token}{ruta}", json=cuerpo)
        else:
            r = await client.get(f"{ENLACES}/{token}")

        assert r.status_code == 404, r.text
        assert r.json()["error_code"] == "INVITE_LINK_NOT_FOUND"
        assert token not in r.text


class _NoSeLlama:
    async def execute(self, *_args, **_kwargs):
        raise AssertionError("un token de más de 64 no llega a comprobar su firma")


@pytest.mark.parametrize("ruta", ["", "/join", "/claim", "/card"])
async def test_too_long_token_never_reaches_the_signature(client, ruta):
    """
    T3. Given un token de 70 caracteres y los casos de uso que no se deben llamar
    When: la vista previa, entrar, ocupar o la tarjeta
    Then: 404 (la tarjeta, la genérica) sin mirar su firma: el largo se mira a mano antes
    """
    from main import app
    from src.config.dependencies import (
        get_join_by_invite_link_use_case,
        get_preview_invite_link_use_case,
    )

    bea = await _persona(client, "Bea")
    token = "z" * 70
    app.dependency_overrides[get_preview_invite_link_use_case] = _NoSeLlama
    app.dependency_overrides[get_join_by_invite_link_use_case] = _NoSeLlama
    try:
        set_auth_cookies(client, bea["cookies"])
        if ruta in ("/join", "/claim"):
            cuerpo = {"participant_id": str(uuid.uuid4())} if ruta == "/claim" else None
            r = await client.post(f"{ENLACES}/{token}{ruta}", json=cuerpo)
        else:
            r = await client.get(f"{ENLACES}/{token}{ruta}")
    finally:
        app.dependency_overrides.pop(get_preview_invite_link_use_case, None)
        app.dependency_overrides.pop(get_join_by_invite_link_use_case, None)

    assert r.status_code == (200 if ruta == "/card" else 404), r.text
    assert token not in r.text
