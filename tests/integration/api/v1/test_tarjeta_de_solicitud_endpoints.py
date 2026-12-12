"""
En el listado y en «Mis competiciones», un privado en el que solo se tiene una solicitud
sale como tarjeta «Solicitud enviada», con lo básico de la vista previa del enlace (11 dic
2026; ADR-066). Lo demás, con la regla común de quién ve el privado, en lote.

| Caso | Quien lista                                          | Le sale el privado           |
|------|------------------------------------------------------|------------------------------|
| T1   | con solo su solicitud (REQUESTED)                    | tarjeta reducida             |
| T2   | la retira con su `enrollment_id`                     | ya no sale                   |
| T3   | aprobado                                             | la tarjeta entera            |
| T4   | quitado, con una invitación de antes de quitarle     | no sale                      |
| T5   | con solo su solicitud, en «las de los demás»         | no sale (es de las suyas)    |
| T6   | con una invitación ya retirada o caducada            | no sale                      |
| T7   | con una invitación viva a su correo verificado       | la tarjeta entera            |
| T8   | con su solicitud y una invitación viva posterior     | la tarjeta entera            |
| T9   | rechazada que vuelve a pedir (nueva solicitud)       | tarjeta reducida             |
| T10  | entera y reducida mezcladas                          | en el orden del listado      |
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
from tests.integration.api.v1.test_quitado_sin_invitaciones_endpoints import (
    _inscripcion_id,
    _invitacion_pendiente,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

TARJETA = {
    "limited",
    "id",
    "name",
    "organizer_name",
    "start_date",
    "end_date",
    "tournament_type",
    "status",
    "visibility",
    "user_enrollment_status",
    "my_enrollment_id",
}


async def _lista(client: AsyncClient, quien, **params) -> list[dict]:
    set_auth_cookies(client, quien["cookies"])
    r = await client.get("/api/v1/competitions", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _de(lista, torneo) -> list[dict]:
    return [c for c in lista if c["id"] == torneo["id"]]


async def _con_solicitud(client):
    ana, carla = await _persona(client, "Ana"), await _persona(client, "Carla")
    set_auth_cookies(client, ana["cookies"])
    perfil = await client.patch("/api/v1/users/profile", json={"alias": "Anita"})
    assert perfil.status_code == 200, perfil.text
    torneo = await _torneo(client, ana)
    enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
    set_auth_cookies(client, ana["cookies"])
    await client.post(f"{ENLACES}/{enlace['id']}/approval", json={"requires_approval": True})
    assert (await _entra(client, carla, enlace["token"])).json()["pending_approval"]
    return ana, carla, torneo


class TestLaSolicitud:
    @pytest.mark.parametrize("mias", [None, "true"])
    async def test_a_mere_request_lists_as_a_reduced_card(self, client: AsyncClient, mias):
        """T1. Given Carla con solo su solicitud / When lista (todas o las suyas) / Then reducida."""
        _ana, carla, torneo = await _con_solicitud(client)
        params = {"my_competitions": mias} if mias else {}

        (tarjeta,) = _de(await _lista(client, carla, **params), torneo)

        assert set(tarjeta) == TARJETA
        assert tarjeta == {
            "limited": True,
            "id": torneo["id"],
            "name": "Copa de Invierno",
            "organizer_name": "Anita",
            "start_date": torneo["start_date"],
            "end_date": torneo["end_date"],
            "tournament_type": "RYDER_CUP",
            "status": torneo["status"],
            "visibility": "PRIVATE",
            "user_enrollment_status": "REQUESTED",
            "my_enrollment_id": await _inscripcion_id(torneo, carla),
        }

    async def test_withdrawing_it_by_its_enrollment_id_removes_the_card(self, client: AsyncClient):
        """T2. Given su tarjeta reducida / When la retira con su id / Then ya no sale."""
        _ana, carla, torneo = await _con_solicitud(client)
        (tarjeta,) = _de(await _lista(client, carla, my_competitions="true"), torneo)

        set_auth_cookies(client, carla["cookies"])
        r = await client.post(f"/api/v1/enrollments/{tarjeta['my_enrollment_id']}/cancel")

        assert r.status_code == 200, r.text
        assert _de(await _lista(client, carla, my_competitions="true"), torneo) == []

    async def test_others_listing_does_not_include_it(self, client: AsyncClient):
        """T5. Given Carla con solo su solicitud / When lista las de los demás / Then no sale."""
        _ana, carla, torneo = await _con_solicitud(client)

        assert _de(await _lista(client, carla, my_competitions="false"), torneo) == []


class TestLaReglaComun:
    async def test_an_approved_player_gets_the_whole_card(self, client: AsyncClient):
        """T3. Given Bea aprobada / When lista / Then la tarjeta entera, sin `limited`."""
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200

        (tarjeta,) = _de(await _lista(client, bea), torneo)

        assert tarjeta["limited"] is False
        assert tarjeta["user_enrollment_status"] == "APPROVED"
        assert "max_players" in tarjeta

    @pytest.mark.parametrize("mias", [None, "true"])
    async def test_removed_with_an_older_invitation_is_not_listed(self, client: AsyncClient, mias):
        """T4. Given Bea quitada con una invitación de antes / When lista / Then no sale."""
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(
            f"/api/v1/enrollments/{await _inscripcion_id(torneo, bea)}/remove"
        )
        assert quitar.status_code == 200, quitar.text
        await _invitacion_pendiente(torneo, ana, bea, minutos=60)
        params = {"my_competitions": mias} if mias else {}

        assert _de(await _lista(client, bea, **params), torneo) == []

    @pytest.mark.parametrize("estado", ["CANCELLED", "EXPIRED"])
    async def test_a_dead_invitation_does_not_list_it(self, client: AsyncClient, estado):
        """T6. Given Bea con una invitación retirada o caducada / When lista / Then no sale."""
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        await _invitacion_pendiente(torneo, ana, bea, estado=estado)

        assert _de(await _lista(client, bea), torneo) == []
        assert _de(await _lista(client, bea, my_competitions="true"), torneo) == []

    async def test_an_invitation_to_the_verified_email_lists_it_whole(self, client: AsyncClient):
        """T7. Given Bea con una invitación solo a su correo (verificado) / Then entera."""
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        await _invitacion_pendiente(torneo, ana, bea, a_su_cuenta=False)

        (tarjeta,) = _de(await _lista(client, bea), torneo)
        (de_las_mias,) = _de(await _lista(client, bea, my_competitions="true"), torneo)

        assert tarjeta["limited"] is False and de_las_mias["limited"] is False

    async def test_a_request_with_a_later_live_invitation_lists_whole(self, client: AsyncClient):
        """T8. Given Carla con su solicitud y luego una invitación de Ana / Then entera."""
        ana, carla, torneo = await _con_solicitud(client)
        await _invitacion_pendiente(torneo, ana, carla)

        (tarjeta,) = _de(await _lista(client, carla, my_competitions="true"), torneo)

        assert tarjeta["limited"] is False

    async def test_rejected_and_asking_again_lists_reduced(self, client: AsyncClient):
        """T9. Given Carla rechazada que vuelve a pedir (su solicitud, nueva) / Then reducida."""
        ana, carla, torneo = await _con_solicitud(client)
        set_auth_cookies(client, ana["cookies"])
        inscripcion = await _inscripcion_id(torneo, carla)
        assert (await client.post(f"/api/v1/enrollments/{inscripcion}/reject")).status_code == 200
        # Vuelve a pedir: como si la hubiera readmitido para pedirlo (sin la marca), pide
        await sql_en_la_bd_de_test(
            "update enrollments set status = 'REQUESTED', removed_at = null where id = :i",
            i=inscripcion,
        )

        (tarjeta,) = _de(await _lista(client, carla, my_competitions="true"), torneo)

        assert tarjeta["limited"] is True
        assert tarjeta["my_enrollment_id"] == inscripcion

    async def test_whole_and_reduced_cards_keep_the_listing_order(self, client: AsyncClient):
        """T10. Given una suya entera y una reducida / When lista las suyas / Then en su orden."""
        _ana, carla, pedida = await _con_solicitud(client)
        propia = await _torneo(client, carla)

        lista = await _lista(client, carla, my_competitions="true")

        assert [(c["id"], c["limited"]) for c in lista] == [
            (propia["id"], False),
            (pedida["id"], True),
        ]
