"""
El resumen público (`/summary`) de un torneo privado, para quien no lo ve (11 dic 2026;
ADR-066): sin nombre ni fechas, solo lo que lee la página de la clasificación.

| Caso | Quien pide el resumen de un PRIVADO                         | Le sale                   |
|------|-------------------------------------------------------------|---------------------------|
| R1   | sin sesión                                                  | lo mínimo (4 campos)      |
| R1b  | con un token caducado o inválido                            | 401 (la web refresca)     |
| R2   | con sesión, sin nada en él                                  | lo mínimo                 |
| R2b  | con su solicitud pendiente (como su tarjeta reducida)       | entero                    |
| R3   | el organizador; un inscrito aprobado                        | entero                    |
| R4   | de fuera, con la llave de lo jugado (un amigo con evento)   | entero                    |
| R6   | un admin; con una invitación pendiente o en espera          | entero                    |
| R5   | sin sesión, de uno PÚBLICO                                  | entero                    |
"""

import pytest
from httpx import AsyncClient

from tests.conftest import create_admin_user, set_auth_cookies
from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import (
    ENLACES,
    _enlace,
    _entra,
    _persona,
    _torneo,
)
from tests.integration.api.v1.test_quitado_sin_invitaciones_endpoints import (
    _invitacion_pendiente,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

MINIMO = {"visibility", "tournament_type", "has_teams", "status"}
ENTERO = MINIMO | {"id", "name", "start_date", "end_date"}


async def _resumen(client: AsyncClient, torneo, quien=None) -> dict:
    client.cookies.clear()
    if quien is not None:
        set_auth_cookies(client, quien["cookies"])
    r = await client.get(f"/api/v1/competitions/{torneo['id']}/summary")
    assert r.status_code == 200, r.text
    return r.json()


class TestQuienNoLaVe:
    async def test_without_session_only_the_minimum(self, client: AsyncClient):
        """R1. Given un privado / When lo pide alguien sin sesión / Then solo 4 campos."""
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)

        resumen = await _resumen(client, torneo)

        assert set(resumen) == MINIMO
        assert resumen == {
            "visibility": "PRIVATE",
            "tournament_type": "RYDER_CUP",
            "has_teams": True,
            "status": "ACTIVE",
        }

    async def test_with_an_invalid_token_it_is_the_usual_401(self, client: AsyncClient):
        """R1b. Given un privado / When lo pide con un token inválido / Then 401, para refrescar."""
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        client.cookies.clear()
        client.cookies.set("access_token", "no-es-un-token")

        r = await client.get(f"/api/v1/competitions/{torneo['id']}/summary")

        assert r.status_code == 401, r.text

    async def test_an_outsider_gets_the_minimum_and_a_request_the_whole(self, client: AsyncClient):
        """R2, R2b. Given un privado / When uno de fuera y uno con su solicitud / Then mínimo, entero."""
        ana, bea, carla = (
            await _persona(client, "Ana"),
            await _persona(client, "Bea"),
            await _persona(client, "Carla"),
        )
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        set_auth_cookies(client, ana["cookies"])
        await client.post(f"{ENLACES}/{enlace['id']}/approval", json={"requires_approval": True})
        assert (await _entra(client, carla, enlace["token"])).json()["pending_approval"]

        assert set(await _resumen(client, torneo, bea)) == MINIMO
        # Con su solicitud ve lo de su tarjeta reducida: nombre y fechas (ADR-066)
        assert set(await _resumen(client, torneo, carla)) == ENTERO


class TestQuienLaVe:
    async def test_the_organiser_and_an_approved_player_get_it_all(self, client: AsyncClient):
        """R3. Given un privado / When lo piden su organizador y un inscrito / Then entero."""
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200

        de_ana = await _resumen(client, torneo, ana)
        de_bea = await _resumen(client, torneo, bea)

        assert set(de_ana) == set(de_bea) == ENTERO
        assert de_bea["name"] == "Copa de Invierno"
        assert de_bea["start_date"] == torneo["start_date"]

    async def test_an_outsider_with_the_friends_key_gets_it_all(self, client: AsyncClient):
        """R4. Given un privado y uno de fuera con un amigo con evento en él / Then entero."""
        from main import app
        from src.config.dependencies import get_eventos_de_amigos

        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        pedidas = []

        class _ConLlave:
            async def amigos_con_evento_en(self, quien, competition_id):
                pedidas.append((str(quien.value), str(competition_id.value)))
                return frozenset({quien})

        app.dependency_overrides[get_eventos_de_amigos] = _ConLlave
        try:
            resumen = await _resumen(client, torneo, bea)
        finally:
            app.dependency_overrides.pop(get_eventos_de_amigos, None)

        assert set(resumen) == ENTERO
        assert pedidas == [(bea["user"]["id"], torneo["id"])]

    async def test_a_public_one_is_whole_without_session(self, client: AsyncClient):
        """R5. Given uno público / When lo pide alguien sin sesión / Then entero."""
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        set_auth_cookies(client, ana["cookies"])
        r = await client.put(f"/api/v1/competitions/{torneo['id']}", json={"visibility": "PUBLIC"})
        assert r.status_code == 200, r.text

        assert set(await _resumen(client, torneo)) == ENTERO


class TestQuienLaVePorLaRegla:
    async def test_an_admin_gets_it_all(self, client: AsyncClient):
        """R6. Given un privado / When lo pide un admin / Then entero."""
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        admin = await create_admin_user(
            client, f"resumen_admin_{torneo['id'][:8]}@test.com", "P@ssw0rd123!", "Ad", "Min"
        )

        assert set(await _resumen(client, torneo, admin)) == ENTERO

    @pytest.mark.parametrize("estado", ["PENDING", "ON_HOLD"])
    async def test_an_invitee_pending_or_on_hold_gets_it_all(self, client: AsyncClient, estado):
        """R6. Given Bea con una invitación pendiente o en espera / Then entero."""
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        await _invitacion_pendiente(torneo, ana, bea, estado=estado)

        assert set(await _resumen(client, torneo, bea)) == ENTERO
