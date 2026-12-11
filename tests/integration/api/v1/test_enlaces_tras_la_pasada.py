"""
Decisiones del dueño tras la pasada en el Kind (11 dic 2026; ADR-066).

| Caso | Situación                                                  | Resultado                     |
|------|------------------------------------------------------------|-------------------------------|
| D3   | Quitado por el organizador y luego re-invitado             | El enlace le deja entrar;     |
|      |                                                            | readmitido, invitación aceptada|
"""

import pytest
from httpx import AsyncClient

from tests.conftest import set_auth_cookies, sql_en_la_bd_de_test
from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import (
    ENLACES,
    _enlace,
    _entra,
    _persona,
    _torneo,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _fila(torneo_id, persona):
    return (
        await sql_en_la_bd_de_test(
            "select id, status, removed_by_organizer, joined_via_link_id from enrollments "
            "where competition_id = :c and user_id = :u",
            c=torneo_id,
            u=persona["user"]["id"],
        )
    ).first()


class TestQuitadoYReinvitado:
    async def test_removed_then_invited_again_enters_with_the_link(self, client: AsyncClient):
        """
        D3. Given Bea entró con el enlace, Ana la quitó y luego la volvió a invitar
        When: Bea entra con el enlace
        Then: dentro (200), sin la marca de quitada, y su invitación aceptada
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(
            f"/api/v1/enrollments/{(await _fila(torneo['id'], bea)).id}/remove"
        )
        assert quitar.status_code == 200, quitar.text
        assert (await _entra(client, bea, enlace["token"])).status_code == 409
        set_auth_cookies(client, ana["cookies"])
        invitada = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )
        assert invitada.status_code == 201, invitada.text

        vuelve = await _entra(client, bea, enlace["token"])

        assert vuelve.status_code == 200, vuelve.text
        fila = await _fila(torneo["id"], bea)
        assert (fila.status, fila.removed_by_organizer) == ("APPROVED", False)
        estado = await sql_en_la_bd_de_test(
            "select status from invitations where id = :i", i=invitada.json()["id"]
        )
        assert estado.scalar() == "ACCEPTED"


async def _aprobacion(client, persona, link_id, valor: bool):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(f"{ENLACES}/{link_id}/approval", json={"requires_approval": valor})


class TestSolicitudQuePasaAlEnlaceNuevo:
    async def test_request_moves_to_the_new_link_and_enters_on_turning_it_off(
        self, client: AsyncClient
    ):
        """
        D4. Given la aprobación encendida; Bea pidió entrar por el enlace A; Ana saca otro (B)
        When: Bea vuelve a pedir por B y Ana apaga la aprobación en B
        Then: su solicitud pasa a B y entra (approved_count 1)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        a = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, a["id"], True)
        await _entra(client, bea, a["token"])
        set_auth_cookies(client, ana["cookies"])
        b = (await client.post(f"{ENLACES}/{a['id']}/rotate")).json()

        otra_vez = await _entra(client, bea, b["token"])
        por_b = (await _fila(torneo["id"], bea)).joined_via_link_id
        apagada = await _aprobacion(client, ana, b["id"], False)

        assert otra_vez.json()["pending_approval"] is True
        assert str(por_b) == b["id"]
        assert apagada.json()["approved_count"] == 1
        assert (await _fila(torneo["id"], bea)).status == "APPROVED"
