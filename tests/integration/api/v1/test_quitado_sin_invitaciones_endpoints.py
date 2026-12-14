"""
Al quitar o rechazar a alguien, sus invitaciones pendientes a ese torneo se retiran, y una
invitación de antes de quitarle no le readmite ni le abre el torneo (11 dic 2026;
ADR-066).

| Caso | Situación                                                  | Resultado                     |
|------|------------------------------------------------------------|-------------------------------|
| Q1   | Bea, con una invitación pendiente, quitada por Ana         | la invitación, retirada       |
| Q2   | Carla, con su solicitud y una invitación, rechazada        | la invitación, retirada       |
| Q3   | Una invitación de antes de quitarla (de datos de antes)    | no abre la ficha, no sale en  |
|      |                                                            | sus invitaciones ni en el     |
|      |                                                            | número; aceptarla: 409        |
|      |                                                            | INVITATION_SUPERSEDED y queda |
|      |                                                            | retirada                      |
| Q4   | Rechazada, con o sin invitación previa: vuelve al enlace   | 409 CLOSED en los dos         |
| Q5   | Una de antes de quitarla y ya vencida                      | sale en sus invitaciones como |
|      |                                                            | EXPIRED (historial)           |
| Q6   | Ana vuelve a invitar a Bea, quitada con una de antes       | 201; la vieja, CANCELLED      |
| Q7   | Y la invita una tercera vez (la nueva, de después, sigue)  | 409: ya hay una pendiente     |
| Q8   | El aviso de una invitación que queda superada (datos de    | no cuenta como novedad ni en  |
|      | antes)                                                     | el número                     |
| Q9   | La vista previa del enlace, para la quitada (con sesión);  | CLOSED; sin sesión u otra     |
|      | re-invitada después                                        | persona, OPEN; re-invitada,   |
|      |                                                            | OPEN                          |
| Q10  | La vista previa a quien ya está dentro (aunque su última   | no CLOSED (como `already_in`) |
|      | invitación se retirara)                                    |                               |
"""

import uuid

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


async def _invitacion_pendiente(
    torneo, ana, persona, *, minutos: int = 0, estado: str = "PENDING", a_su_cuenta: bool = True
) -> str:
    """Una invitación a `persona` (a su cuenta o solo a su correo), como las de antes, sin la API."""
    invitacion_id = str(uuid.uuid4())
    await sql_en_la_bd_de_test(
        "insert into invitations (id, competition_id, inviter_id, invitee_email, "
        "invitee_user_id, status, expires_at, created_at, updated_at, sent_by_email) values "
        "(:i, :c, :a, :e, :u, :s, now() + interval '7 days', "
        "now() - make_interval(mins => :h), now(), false)",
        i=invitacion_id,
        c=torneo["id"],
        a=ana["user"]["id"],
        e=persona["user"]["email"],
        u=persona["user"]["id"] if a_su_cuenta else None,
        s=estado,
        h=minutos,
    )
    return invitacion_id


async def _estado_de(invitacion_id) -> str:
    fila = await sql_en_la_bd_de_test(
        "select status from invitations where id = :i", i=invitacion_id
    )
    return fila.scalar_one()


async def _inscripcion_id(torneo, persona) -> str:
    fila = await sql_en_la_bd_de_test(
        "select id from enrollments where competition_id = :c and user_id = :u",
        c=torneo["id"],
        u=persona["user"]["id"],
    )
    return str(fila.scalar_one())


class TestQuitarRetiraSusInvitaciones:
    async def test_removing_withdraws_the_pending_invitation(self, client: AsyncClient):
        """
        Q1. Given Bea dentro, con invitaciones abiertas (a su cuenta, a su correo, en espera)
        When: Ana la quita
        Then: retiradas; la de otra persona y la suya a otro torneo, igual
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        suyas = [
            await _invitacion_pendiente(torneo, ana, bea),
            await _invitacion_pendiente(torneo, ana, bea, a_su_cuenta=False),
            await _invitacion_pendiente(torneo, ana, bea, estado="ON_HOLD"),
        ]
        carla, dani = await _persona(client, "Carla"), await _persona(client, "Dani")
        otras = [
            await _invitacion_pendiente(torneo, ana, carla),
            await _invitacion_pendiente(await _torneo(client, dani), dani, bea),
        ]

        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(
            f"/api/v1/enrollments/{await _inscripcion_id(torneo, bea)}/remove"
        )

        assert quitar.status_code == 200, quitar.text
        assert [await _estado_de(i) for i in suyas] == ["CANCELLED"] * 3
        assert [await _estado_de(i) for i in otras] == ["PENDING"] * 2

    async def test_rejecting_withdraws_the_pending_invitation(self, client: AsyncClient):
        """
        Q2. Given Carla con su solicitud por el enlace y una invitación de Ana
        When: Ana rechaza su solicitud
        Then: la invitación, retirada: no le readmite después
        """
        ana, carla = await _persona(client, "Ana"), await _persona(client, "Carla")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        set_auth_cookies(client, ana["cookies"])
        await client.post(f"{ENLACES}/{enlace['id']}/approval", json={"requires_approval": True})
        assert (await _entra(client, carla, enlace["token"])).json()["pending_approval"]
        invitacion = await _invitacion_pendiente(torneo, ana, carla)

        set_auth_cookies(client, ana["cookies"])
        rechazar = await client.post(
            f"/api/v1/enrollments/{await _inscripcion_id(torneo, carla)}/reject"
        )

        assert rechazar.status_code == 200, rechazar.text
        assert await _estado_de(invitacion) == "CANCELLED"


class TestInvitacionDeAntesDeQuitar:
    async def test_an_invitation_from_before_the_removal_neither_readmits_nor_opens(
        self, client: AsyncClient
    ):
        """
        Q3. Given Bea quitada por Ana, con una invitación pendiente de antes de quitarla
            (de antes de que quitar las retirara)
        When: Bea la acepta, y pide la ficha
        Then: 409 al aceptarla; la ficha, 404: no le readmite ni le abre el torneo
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(
            f"/api/v1/enrollments/{await _inscripcion_id(torneo, bea)}/remove"
        )
        assert quitar.status_code == 200, quitar.text
        set_auth_cookies(client, bea["cookies"])
        numero_antes = (await client.get("/api/v1/users/me/badge")).json()["count"]
        invitacion = await _invitacion_pendiente(torneo, ana, bea, minutos=60)
        # Una ya respondida, de antes, sigue en su historial
        respondida = await _invitacion_pendiente(torneo, ana, bea, minutos=120, estado="DECLINED")

        set_auth_cookies(client, bea["cookies"])
        ficha = await client.get(f"/api/v1/competitions/{torneo['id']}")
        mias = await client.get("/api/v1/invitations/me")
        numero = (await client.get("/api/v1/users/me/badge")).json()["count"]
        aceptar = await client.post(
            f"/api/v1/invitations/{invitacion}/respond", json={"action": "ACCEPT"}
        )

        assert ficha.status_code == 404, ficha.text
        assert mias.status_code == 200, mias.text
        listadas = {i["id"] for i in mias.json()["invitations"]}
        assert invitacion not in listadas
        assert respondida in listadas
        assert numero == numero_antes
        assert aceptar.status_code == 409, aceptar.text
        assert aceptar.json()["error_code"] == "INVITATION_SUPERSEDED"
        assert await _estado_de(invitacion) == "CANCELLED"


class TestElEnlaceTrasRechazar:
    @pytest.mark.parametrize("con_invitacion", [False, True])
    async def test_after_a_rejection_the_link_is_closed_either_way(
        self, client: AsyncClient, con_invitacion
    ):
        """
        Q4. Given Carla con su solicitud por el enlace (y, o no, una invitación de Ana)
        When: Ana la rechaza y Carla vuelve al enlace
        Then: 409 CLOSED en los dos casos: la invitación se retiró al rechazarla
        """
        ana, carla = await _persona(client, "Ana"), await _persona(client, "Carla")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        set_auth_cookies(client, ana["cookies"])
        await client.post(f"{ENLACES}/{enlace['id']}/approval", json={"requires_approval": True})
        assert (await _entra(client, carla, enlace["token"])).json()["pending_approval"]
        if con_invitacion:
            await _invitacion_pendiente(torneo, ana, carla)
        set_auth_cookies(client, ana["cookies"])
        rechazar = await client.post(
            f"/api/v1/enrollments/{await _inscripcion_id(torneo, carla)}/reject"
        )
        assert rechazar.status_code == 200, rechazar.text

        otra_vez = await _entra(client, carla, enlace["token"])

        assert otra_vez.status_code == 409, otra_vez.text
        assert otra_vez.json()["reason"] == "CLOSED"


class TestSuHistorial:
    async def test_an_older_one_already_due_shows_as_expired(self, client: AsyncClient):
        """
        Q5. Given Bea quitada, con una invitación de antes de quitarla que ya venció
        When: pide sus invitaciones
        Then: sale como EXPIRED: caducada en su historial, no escondida como abierta
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(
            f"/api/v1/enrollments/{await _inscripcion_id(torneo, bea)}/remove"
        )
        assert quitar.status_code == 200, quitar.text
        vencida = await _invitacion_pendiente(torneo, ana, bea, minutos=60)
        await sql_en_la_bd_de_test(
            "update invitations set expires_at = now() - interval '1 minute' where id = :i",
            i=vencida,
        )

        set_auth_cookies(client, bea["cookies"])
        mias = await client.get("/api/v1/invitations/me")

        assert mias.status_code == 200, mias.text
        estados = {i["id"]: i["status"] for i in mias.json()["invitations"]}
        assert estados.get(vencida) == "EXPIRED"


class TestVolverAInvitar:
    async def test_the_organiser_can_invite_again_over_a_superseded_one(self, client: AsyncClient):
        """
        Q6. Given Bea quitada, con una invitación pendiente de antes de quitarla
        When: Ana la vuelve a invitar
        Then: 201 (la vieja no cuenta como «ya hay una pendiente») y la vieja, retirada
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(
            f"/api/v1/enrollments/{await _inscripcion_id(torneo, bea)}/remove"
        )
        assert quitar.status_code == 200, quitar.text
        vieja = await _invitacion_pendiente(torneo, ana, bea, minutos=60)

        set_auth_cookies(client, ana["cookies"])
        otra = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )

        assert otra.status_code == 201, otra.text
        assert await _estado_de(vieja) == "CANCELLED"

        # Q7: la nueva es de después de quitarla: esa sí impide mandar otra
        set_auth_cookies(client, ana["cookies"])
        tercera = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )
        assert tercera.status_code == 409, tercera.text


class TestElAvisoDeLaSuperada:
    async def test_the_notice_of_a_superseded_invitation_is_not_news(self, client: AsyncClient):
        """
        Q8. Given Ana invita a Bea (su aviso, sin ver) y, de datos de antes, una baja de Bea
            posterior a la invitación que no la retiró
        When: Bea pide su número y lo nuevo de Actividad
        Then: los dos bajan en uno: la invitación ya no cuenta y su aviso tampoco
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        set_auth_cookies(client, ana["cookies"])
        invitada = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )
        assert invitada.status_code == 201, invitada.text
        set_auth_cookies(client, bea["cookies"])
        numero = (await client.get("/api/v1/users/me/badge")).json()["count"]
        nuevo = (await client.get("/api/v1/users/me/feed/unseen-count")).json()["unseen_count"]

        # La baja de otra persona en ese torneo no le toca a ella
        carla = await _persona(client, "Carla")
        await sql_en_la_bd_de_test(
            "insert into enrollments (id, competition_id, user_id, status, created_at, "
            "updated_at, removed_at) values (:i, :c, :u, 'WITHDRAWN', now(), now(), now())",
            i=str(uuid.uuid4()),
            c=torneo["id"],
            u=carla["user"]["id"],
        )
        set_auth_cookies(client, bea["cookies"])
        assert (await client.get("/api/v1/users/me/feed/unseen-count")).json()[
            "unseen_count"
        ] == nuevo
        # Y su número tampoco cambia: la invitación de Bea sigue pendiente
        assert (await client.get("/api/v1/users/me/badge")).json()["count"] == numero
        await sql_en_la_bd_de_test(
            "insert into enrollments (id, competition_id, user_id, status, created_at, "
            "updated_at, removed_at) values (:i, :c, :u, 'WITHDRAWN', now(), now(), now())",
            i=str(uuid.uuid4()),
            c=torneo["id"],
            u=bea["user"]["id"],
        )

        set_auth_cookies(client, bea["cookies"])
        numero_despues = (await client.get("/api/v1/users/me/badge")).json()["count"]
        nuevo_despues = (await client.get("/api/v1/users/me/feed/unseen-count")).json()[
            "unseen_count"
        ]

        assert (numero_despues, nuevo_despues) == (numero - 1, nuevo - 1)


class TestLaVistaPreviaDeLaQuitada:
    async def test_the_preview_says_closed_to_the_removed_viewer(self, client: AsyncClient):
        """
        Q9. Given Bea quitada por Ana, sin invitación nueva
        When: miran la vista previa del enlace Bea (con sesión), alguien sin sesión y Carla
        Then: a Bea, CLOSED ya (sin esperar a pulsar); a los otros, OPEN; y tras volver a
              invitarla, a Bea también OPEN
        """
        ana, bea, carla = (
            await _persona(client, "Ana"),
            await _persona(client, "Bea"),
            await _persona(client, "Carla"),
        )
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(
            f"/api/v1/enrollments/{await _inscripcion_id(torneo, bea)}/remove"
        )
        assert quitar.status_code == 200, quitar.text

        async def _estado(quien):
            client.cookies.clear()
            if quien is not None:
                set_auth_cookies(client, quien["cookies"])
            r = await client.get(f"{ENLACES}/{enlace['token']}")
            assert r.status_code == 200, r.text
            return r.json()["state"]

        assert (await _estado(bea), await _estado(None), await _estado(carla)) == (
            "CLOSED",
            "OPEN",
            "OPEN",
        )
        set_auth_cookies(client, ana["cookies"])
        otra = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )
        assert otra.status_code == 201, otra.text
        assert await _estado(bea) == "OPEN"


class TestLaVistaPreviaDeQuienYaEsta:
    async def test_the_preview_does_not_say_closed_to_someone_already_in(self, client: AsyncClient):
        """
        Q10. Given Bea dentro (por el enlace) y una invitación suya retirada después
        When: mira la vista previa con su sesión
        Then: OPEN: entrar le diría `already_in`, no que está cerrado
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        await _invitacion_pendiente(torneo, ana, bea, estado="CANCELLED")

        client.cookies.clear()
        set_auth_cookies(client, bea["cookies"])
        vista = await client.get(f"{ENLACES}/{enlace['token']}")
        entrar = await _entra(client, bea, enlace["token"])

        assert vista.json()["state"] == "OPEN"
        assert (entrar.status_code, entrar.json()["already_in"]) == (200, True)
