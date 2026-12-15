"""
Aprobar cada entrada que llega por el enlace de un torneo, de punta a punta (ADR-066).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| A1   | El organizador lo enciende; Bea entra (y otra vez)     | Solicitud REQUESTED con el enlace; no  |
|      |                                                        | ocupa plaza; la vista previa lo dice;  |
|      |                                                        | sin aviso de «se ha unido»             |
| A4   | El organizador la aprueba; rechaza la de Carla         | APPROVED con el enlace; Carla, 409     |
|      |                                                        | CLOSED al volver                       |
| A8   | Sacar otro y apagarlo                                  | Se conserva; apagarlo aprueba la de    |
|      |                                                        | Dora                                   |
| A9   | Apagarlo con más solicitudes que plazas                | Entran las primeras en llegar; el resto|
|      |                                                        | sigue pendiente                        |
| A7   | En una partida rápida / de otro / anulado / público    | 422 / 404 / 409 REVOKED / 422          |
| A10  | Privado con ella encendida que pasa a público          | No se aplica: la vista previa lo dice  |
|      |                                                        | y se entra directo                     |
| S4   | Aprobar o rechazar la solicitud                        | El número del organizador vuelve; el   |
|      |                                                        | aviso sigue en Actividad               |
| A11  | Apagarla otra vez («false» repetido)                   | No aprueba más: solo al pasar de       |
|      |                                                        | encendida a apagada                    |
| A12  | Apagarla en un enlace anulado / en una partida         | Entran las suyas / 200, nada           |
| A13  | Vista previa con sesión, ya invitado                   | `requires_approval` false para él      |
"""

import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import (
    create_admin_user,
    create_authenticated_user,
    create_competition,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import _torneo
from tests.integration.api.v1.test_quick_match_endpoints import _create_approved_golf_course

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "P@ssw0rd123!"
ENLACES = "/api/v1/invite-links"


async def _persona(client, nombre) -> dict:
    return await create_authenticated_user(
        client, f"apr_{nombre.lower()}_{uuid.uuid4().hex[:6]}@test.com", CLAVE, nombre, "Aprueba"
    )


async def _enlace(client, persona, kind, target_id) -> dict:
    set_auth_cookies(client, persona["cookies"])
    r = await client.post(ENLACES, json={"target_kind": kind, "target_id": target_id})
    assert r.status_code == 200, r.text
    return r.json()


async def _aprobacion(client, persona, link_id, valor: bool):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(f"{ENLACES}/{link_id}/approval", json={"requires_approval": valor})


async def _entra(client, persona, token):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(f"{ENLACES}/{token}/join")


async def _inscripcion(torneo_id, persona):
    return (
        await sql_en_la_bd_de_test(
            "select id, status, joined_via_link_id from enrollments "
            "where competition_id = :c and user_id = :u",
            c=torneo_id,
            u=persona["user"]["id"],
        )
    ).first()


class TestAprobarCadaEntrada:
    async def test_join_leaves_a_request_that_takes_no_place(self, client: AsyncClient):
        """
        Given: el torneo de Ana con la aprobación encendida en su enlace
        When: Bea entra con él, y otra vez
        Then: su solicitud REQUESTED con el enlace, la misma las dos veces; las plazas
              libres no cambian; la vista previa dice que se revisa; a Ana no le llega
              «se ha unido» (le llega que pide entrar) (A1, A3, A5, A6)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])

        encendida = await _aprobacion(client, ana, enlace["id"], True)
        client.cookies.clear()
        antes = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        primera = await _entra(client, bea, enlace["token"])
        segunda = await _entra(client, bea, enlace["token"])
        client.cookies.clear()
        despues = (await client.get(f"{ENLACES}/{enlace['token']}")).json()

        assert encendida.status_code == 200, encendida.text
        assert encendida.json()["requires_approval"] is True
        assert antes["requires_approval"] is True
        assert (primera.status_code, segunda.status_code) == (200, 200), primera.text
        assert (primera.json()["already_in"], primera.json()["pending_approval"]) == (False, True)
        # `already_in` solo dice «dentro»: la segunda vez sigue siendo una solicitud
        assert (segunda.json()["already_in"], segunda.json()["pending_approval"]) == (False, True)
        fila = await _inscripcion(torneo["id"], bea)
        assert fila.status == "REQUESTED"
        assert str(fila.joined_via_link_id) == enlace["id"]
        assert despues["free_places"] == antes["free_places"]
        avisos = await sql_en_la_bd_de_test(
            "select count(*) from activity_events where user_id = :u "
            "and type = 'INVITE_LINK_JOINED'",
            u=ana["user"]["id"],
        )
        assert avisos.scalar() == 0

    async def test_organiser_approves_or_rejects_with_the_usual_buttons(self, client: AsyncClient):
        """
        Given: las solicitudes de Bea y Carla por el enlace
        When: Ana aprueba la de Bea y rechaza la de Carla
        Then: Bea APPROVED con el enlace (y el enlace ya le dice que está dentro); Carla,
              409 CLOSED al volver con el enlace (A4)
        """
        ana = await _persona(client, "Ana")
        bea, carla = await _persona(client, "Bea"), await _persona(client, "Carla")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        await _entra(client, bea, enlace["token"])
        await _entra(client, carla, enlace["token"])
        de_bea, de_carla = (
            await _inscripcion(torneo["id"], bea),
            await _inscripcion(torneo["id"], carla),
        )

        set_auth_cookies(client, ana["cookies"])
        aprobada = await client.post(f"/api/v1/enrollments/{de_bea.id}/approve")
        set_auth_cookies(client, ana["cookies"])
        rechazada = await client.post(f"/api/v1/enrollments/{de_carla.id}/reject")
        bea_otra_vez = await _entra(client, bea, enlace["token"])
        carla_otra_vez = await _entra(client, carla, enlace["token"])

        assert (aprobada.status_code, rechazada.status_code) == (200, 200), aprobada.text
        fila = await _inscripcion(torneo["id"], bea)
        assert (fila.status, str(fila.joined_via_link_id)) == ("APPROVED", enlace["id"])
        assert (bea_otra_vez.json()["already_in"], bea_otra_vez.json()["pending_approval"]) == (
            True,
            False,
        )
        assert carla_otra_vez.status_code == 409, carla_otra_vez.text
        assert carla_otra_vez.json()["reason"] == "CLOSED"

    async def test_leaked_rotated_and_turned_off_in_the_new_one(self, client: AsyncClient):
        """
        Given: la aprobación encendida y la solicitud de Dora por ese enlace, que se filtró
        When: Ana saca otro enlace y apaga la aprobación en el nuevo
        Then: el nuevo la conserva; al apagarla en él, Dora sigue pendiente: solo entran las
              de ese enlace (decisión del dueño, M2) (A1, A8)
        """
        ana, dora = await _persona(client, "Ana"), await _persona(client, "Dora")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        await _entra(client, dora, enlace["token"])

        set_auth_cookies(client, ana["cookies"])
        nuevo = (await client.post(f"{ENLACES}/{enlace['id']}/rotate")).json()
        apagada = await _aprobacion(client, ana, nuevo["id"], False)

        assert nuevo["requires_approval"] is True
        assert apagada.json()["requires_approval"] is False
        assert apagada.json()["approved_count"] == 0
        assert (await _inscripcion(torneo["id"], dora)).status == "REQUESTED"

    async def test_quick_match_other_user_or_revoked_link_is_refused(self, client: AsyncClient):
        """
        Given: el enlace de una partida rápida de Ana, el de su torneo y uno anulado
        When: Ana intenta encenderla en la partida y en el anulado; Bea, en el torneo
        Then: 422 INVITE_LINK_APPROVAL_NOT_SUPPORTED (también en un torneo público); 409
              REVOKED; 404 (A7)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        admin = await create_admin_user(
            client, f"apr_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Aprueba"
        )
        campo = await _create_approved_golf_course(client, admin, ana)
        set_auth_cookies(client, ana["cookies"])
        partida = (
            await client.post(
                "/api/v1/quick-matches",
                json={"golf_course_id": campo, "scoring_format": "STABLEFORD"},
            )
        ).json()["id"]
        de_la_partida = await _personal(client, ana, partida)
        torneo = await _torneo(client, ana)
        del_torneo = await _enlace(client, ana, "COMPETITION", torneo["id"])
        set_auth_cookies(client, ana["cookies"])
        nuevo = (await client.post(f"{ENLACES}/{del_torneo['id']}/rotate")).json()

        publico = await create_competition(
            client,
            ana["cookies"],
            {
                "name": "Copa Abierta",
                "start_date": torneo["start_date"],
                "end_date": torneo["end_date"],
                "main_country": "ES",
                "play_mode": "HANDICAP",
                "visibility": "PUBLIC",
            },
        )
        await sql_en_la_bd_de_test(
            "update competitions set visibility = 'PUBLIC' where id = :c", c=publico["id"]
        )
        del_publico = await _enlace(client, ana, "COMPETITION", publico["id"])

        en_la_partida = await _aprobacion(client, ana, de_la_partida["id"], True)
        en_el_publico = await _aprobacion(client, ana, del_publico["id"], True)
        en_el_anulado = await _aprobacion(client, ana, del_torneo["id"], True)
        de_otra = await _aprobacion(client, bea, nuevo["id"], True)

        assert en_la_partida.status_code == 422, en_la_partida.text
        assert en_la_partida.json()["error_code"] == "INVITE_LINK_APPROVAL_NOT_SUPPORTED"
        assert en_la_partida.json()["reason"] == "QUICK_MATCH"
        assert en_el_publico.status_code == 422, en_el_publico.text
        assert en_el_publico.json()["reason"] == "PUBLIC_TOURNAMENT"
        assert en_el_anulado.status_code == 409, en_el_anulado.text
        assert en_el_anulado.json()["reason"] == "REVOKED"
        assert de_otra.status_code == 404, de_otra.text

    async def test_turning_off_lets_in_the_first_to_arrive_while_they_fit(
        self, client: AsyncClient
    ):
        """
        Given: el torneo de Ana de 3 plazas (ella y 2 libres) y 3 solicitudes por el enlace
        When: Ana apaga la aprobación
        Then: entran Bea y Carla, las primeras en llegar; Dora sigue pendiente (A9)
        """
        ana = await _persona(client, "Ana")
        quienes = [await _persona(client, n) for n in ("Bea", "Carla", "Dora")]
        torneo = await _torneo(client, ana, plazas=3)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        for quien in quienes:
            assert (await _entra(client, quien, enlace["token"])).json()["pending_approval"]

        apagada = await _aprobacion(client, ana, enlace["id"], False)

        assert apagada.status_code == 200, apagada.text
        assert apagada.json()["approved_count"] == 2
        estados = [(await _inscripcion(torneo["id"], q)).status for q in quienes]
        assert estados == ["APPROVED", "APPROVED", "REQUESTED"]

    async def test_private_turned_public_stops_asking(self, client: AsyncClient):
        """
        Given: el torneo privado de Ana con la aprobación encendida, que pasa a público
        When: se ve el enlace y Bea entra con él
        Then: la vista previa dice que no se revisa, y Bea entra directa (A10)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        await sql_en_la_bd_de_test(
            "update competitions set visibility = 'PUBLIC' where id = :c", c=torneo["id"]
        )

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        entrada = await _entra(client, bea, enlace["token"])

        assert vista["requires_approval"] is False
        assert entrada.json()["pending_approval"] is False
        assert (await _inscripcion(torneo["id"], bea)).status == "APPROVED"


async def _numero(client, persona) -> int:
    set_auth_cookies(client, persona["cookies"])
    r = await client.get("/api/v1/users/me/badge")
    assert r.status_code == 200, r.text
    return r.json()["count"]


class TestElAvisoDeLaSolicitud:
    async def test_organiser_is_told_and_it_counts_once_while_pending(self, client: AsyncClient):
        """
        Given: el torneo de Ana con la aprobación encendida
        When: Bea pide entrar con el enlace
        Then: Ana tiene su aviso «pide entrar» con Bea de actor; en su número cuenta una
              vez (la solicitud), no dos (S2)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        antes = await _numero(client, ana)

        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        despues = await _numero(client, ana)

        aviso = (
            await sql_en_la_bd_de_test(
                "select payload from activity_events where user_id = :u "
                "and type = 'INVITE_LINK_ENTRY_REQUESTED'",
                u=ana["user"]["id"],
            )
        ).one()
        assert aviso.payload["player_id"] == bea["user"]["id"]
        assert despues == antes + 1

    async def test_new_link_after_revoking_inherits_approval(self, client: AsyncClient):
        """
        Given: el enlace del torneo de Ana con la aprobación encendida, anulado
        When: Ana pide su enlace otra vez
        Then: el nuevo la conserva (S3)
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        viejo = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, viejo["id"], True)
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"{ENLACES}/{viejo['id']}/revoke")).status_code == 204

        nuevo = await _enlace(client, ana, "COMPETITION", torneo["id"])

        assert nuevo["id"] != viejo["id"]
        assert nuevo["requires_approval"] is True

    async def test_new_link_inherits_from_the_last_one(self, client: AsyncClient):
        """
        Given: un enlace con la aprobación encendida; otro sacado de él, apagada y anulado
        When: Ana pide su enlace otra vez
        Then: apagada: manda el último (S3)
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        primero = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, primero["id"], True)
        set_auth_cookies(client, ana["cookies"])
        segundo = (await client.post(f"{ENLACES}/{primero['id']}/rotate")).json()
        await _aprobacion(client, ana, segundo["id"], False)
        set_auth_cookies(client, ana["cookies"])
        await client.post(f"{ENLACES}/{segundo['id']}/revoke")

        nuevo = await _enlace(client, ana, "COMPETITION", torneo["id"])

        assert nuevo["requires_approval"] is False

    @pytest.mark.parametrize("accion", ["approve", "reject"])
    async def test_deciding_the_request_takes_it_off_the_number(self, client, accion):
        """
        Given: la solicitud de Bea por el enlace, que suma uno al número de Ana
        When: Ana la aprueba o la rechaza
        Then: el número vuelve a lo de antes; el aviso sigue en Actividad (S4)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        antes = await _numero(client, ana)
        await _entra(client, bea, enlace["token"])
        pendiente = await _numero(client, ana)
        fila = await _inscripcion(torneo["id"], bea)

        set_auth_cookies(client, ana["cookies"])
        decidida = await client.post(f"/api/v1/enrollments/{fila.id}/{accion}")
        despues = await _numero(client, ana)

        assert decidida.status_code == 200, decidida.text
        assert (pendiente, despues) == (antes + 1, antes)
        avisos = await sql_en_la_bd_de_test(
            "select count(*) from activity_events where user_id = :u "
            "and type = 'INVITE_LINK_ENTRY_REQUESTED'",
            u=ana["user"]["id"],
        )
        assert avisos.scalar() == 1


class TestApagarYVer:
    async def test_sending_off_again_approves_no_more(self, client: AsyncClient):
        """
        Given: el torneo de Ana de 2 plazas (ella y 1 libre) con 3 solicitudes por el enlace
        When: Ana la apaga (entra 1); se abren más plazas y manda «apagada» otra vez
        Then: la segunda no aprueba a nadie: siguen 2 pendientes (A11)
        """
        ana = await _persona(client, "Ana")
        quienes = [await _persona(client, n) for n in ("Bea", "Carla", "Dora")]
        torneo = await _torneo(client, ana, plazas=2)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        for quien in quienes:
            await _entra(client, quien, enlace["token"])

        await _aprobacion(client, ana, enlace["id"], False)
        primera = [(await _inscripcion(torneo["id"], q)).status for q in quienes]
        await sql_en_la_bd_de_test(
            "update competitions set max_players = 10 where id = :c", c=torneo["id"]
        )
        otra = await _aprobacion(client, ana, enlace["id"], False)

        assert otra.status_code == 200, otra.text
        assert primera == ["APPROVED", "REQUESTED", "REQUESTED"]
        assert [(await _inscripcion(torneo["id"], q)).status for q in quienes] == primera

    async def test_turning_off_a_revoked_link_or_a_match(self, client: AsyncClient):
        """
        Given: Bea pidió entrar por un enlace con la aprobación que Ana luego sustituyó (el
               nuevo la conserva) y Carla por el nuevo; y el enlace de una partida de Ana
        When: Ana la apaga en el anulado; y en el de la partida
        Then: entra Bea, Carla sigue pendiente; la partida, 200 sin cambios (A12)
        """
        ana, bea, carla = [await _persona(client, n) for n in ("Ana", "Bea", "Carla")]
        torneo = await _torneo(client, ana)
        viejo = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, viejo["id"], True)
        await _entra(client, bea, viejo["token"])
        set_auth_cookies(client, ana["cookies"])
        nuevo = (await client.post(f"{ENLACES}/{viejo['id']}/rotate")).json()
        await _entra(client, carla, nuevo["token"])
        admin = await create_admin_user(
            client, f"apr_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Aprueba"
        )
        campo = await _create_approved_golf_course(client, admin, ana)
        set_auth_cookies(client, ana["cookies"])
        partida = (
            await client.post(
                "/api/v1/quick-matches",
                json={"golf_course_id": campo, "scoring_format": "STABLEFORD"},
            )
        ).json()["id"]
        de_la_partida = await _personal(client, ana, partida)

        en_el_anulado = await _aprobacion(client, ana, viejo["id"], False)
        en_la_partida = await _aprobacion(client, ana, de_la_partida["id"], False)

        assert en_el_anulado.status_code == 200, en_el_anulado.text
        assert (await _inscripcion(torneo["id"], bea)).status == "APPROVED"
        assert (await _inscripcion(torneo["id"], carla)).status == "REQUESTED"
        assert en_la_partida.status_code == 200, en_la_partida.text
        assert en_la_partida.json()["requires_approval"] is False

    async def test_preview_with_session_knows_he_is_invited(self, client: AsyncClient):
        """
        Given: el enlace de Ana con la aprobación encendida; Bea invitada por Ana, Carla no
        When: ven la vista previa con su sesión; y un visitante sin ella
        Then: a Bea, que no se revisa; a Carla y al visitante, que sí (A13)
        """
        ana, bea, carla = [await _persona(client, n) for n in ("Ana", "Bea", "Carla")]
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        set_auth_cookies(client, ana["cookies"])
        invitada = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )
        assert invitada.status_code == 201, invitada.text

        vistas = []
        for quien in (bea, carla, None):
            client.cookies.clear()
            if quien is not None:
                set_auth_cookies(client, quien["cookies"])
            vistas.append((await client.get(f"{ENLACES}/{enlace['token']}")).json())

        assert [v["requires_approval"] for v in vistas] == [False, True, True]

    async def test_bulk_approval_takes_them_off_the_number_too(self, client: AsyncClient):
        """
        Given: la solicitud de Bea por el enlace, que suma uno al número de Ana, sin que Ana
               haya abierto su Actividad
        When: Ana apaga la aprobación y Bea entra sola
        Then: el número vuelve a lo de antes: la solicitud ya no está y su aviso pasa a «se ha
              unido» en silencio, que cuenta como visto (B7, D5; decisión del dueño)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        antes = await _numero(client, ana)
        await _entra(client, bea, enlace["token"])
        con_la_solicitud = await _numero(client, ana)

        apagada = await _aprobacion(client, ana, enlace["id"], False)

        assert apagada.json()["approved_count"] == 1
        assert (con_la_solicitud, await _numero(client, ana)) == (antes + 1, antes)
        avisos = (
            (
                await sql_en_la_bd_de_test(
                    "select type from activity_events where user_id = :u "
                    "and type like 'INVITE_LINK_%'",
                    u=ana["user"]["id"],
                )
            )
            .scalars()
            .all()
        )
        assert avisos == ["INVITE_LINK_JOINED"]

    async def test_bulk_approval_skips_who_blocked_the_organiser(self, client: AsyncClient):
        """
        Given: Bea y Carla pidieron entrar por el enlace; luego Bea bloqueó a Ana
        When: Ana apaga la aprobación
        Then: Bea sigue pendiente (el bloqueo se mira en cualquier sentido); Carla entra (M1)
        """
        ana, bea, carla = [await _persona(client, n) for n in ("Ana", "Bea", "Carla")]
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        await _entra(client, bea, enlace["token"])
        await _entra(client, carla, enlace["token"])
        set_auth_cookies(client, bea["cookies"])
        bloqueo = await client.post(f"/api/v1/friends/{ana['user']['id']}/block")
        assert bloqueo.status_code in (200, 201, 204), bloqueo.text

        apagada = await _aprobacion(client, ana, enlace["id"], False)

        assert apagada.json()["approved_count"] == 1
        assert (await _inscripcion(torneo["id"], bea)).status == "REQUESTED"
        assert (await _inscripcion(torneo["id"], carla)).status == "APPROVED"


async def _personal(client, ana, partida) -> dict:
    """El enlace personal de un hueco de la partida: no tiene de grupo (ADR-067)."""
    from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import hueco_con_enlace

    hueco, _ = await hueco_con_enlace(client, ana, partida, "Juan")
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(
        ENLACES, json={"target_kind": "QUICK_MATCH", "target_id": partida, "personal_for": hueco}
    )
    assert r.status_code == 200, r.text
    return r.json()
