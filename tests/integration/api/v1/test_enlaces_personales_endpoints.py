"""
El enlace personal de cada invitado por WhatsApp de una partida rápida, de punta a punta
sobre PostgreSQL (ADR-067, tabla del 14 dic 2026).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| W1   | Ana pide el enlace del hueco de Juan dos veces         | El mismo, personal, sin usar           |
| W2   | El de un amigo, un invitado normal o un hueco ajeno    | 404 INVITE_LINK_NOT_FOUND              |
| W3   | Juan entra en juego sin cambiar la barra               | Su hándicap de juego, el del hueco     |
| W4   | Juan entra en juego con otra barra, con un hoyo        | Su hándicap de juego y los golpes del  |
|      | anotado                                                | hoyo ya anotado, con la suya; el hueco |
|      |                                                        | recuerda la del creador                |
| W5   | Una barra que el campo no tiene / solo el color        | 422 INVALID_TEE / 422; sin gastarlo    |
| W6   | Usado: Ana lo vuelve a pedir; Bea entra con él         | Con `used_at`; 409 ALREADY_USED        |
| W7   | Ana libera a Juan y saca otro                          | El viejo, REVOKED; con el nuevo entra  |
|      |                                                        | Bea, con la barra que puso Ana         |
"""

import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import create_admin_user, create_authenticated_user, set_auth_cookies
from tests.integration.api.v1.test_quick_match_endpoints import _create_approved_golf_course

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "P@ssw0rd123!"
ENLACES = "/api/v1/invite-links"
PARTIDAS = "/api/v1/quick-matches"


async def _persona(client, nombre) -> dict:
    return await create_authenticated_user(
        client, f"per_{nombre.lower()}_{uuid.uuid4().hex[:6]}@test.com", CLAVE, nombre, "Personal"
    )


async def _partida(client, ana) -> str:
    admin = await create_admin_user(
        client, f"per_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Personal"
    )
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(PARTIDAS, json={"golf_course_id": campo, "scoring_format": "STABLEFORD"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _hueco(client, ana, partida, nombre="Juan", **mas) -> str:
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(
        f"{PARTIDAS}/{partida}/participants/guest",
        json={
            "first_name": nombre,
            "handicap": 18.4,
            "tee_color": "WHITE",
            "tee_gender": "MALE",
            "reserved_for_link": True,
            **mas,
        },
    )
    assert r.status_code == 201, r.text
    return next(p for p in r.json()["participants"] if p["first_name"] == nombre)["participant_id"]


async def _enlace(client, ana, partida, hueco):
    set_auth_cookies(client, ana["cookies"])
    return await client.post(
        ENLACES, json={"target_kind": "QUICK_MATCH", "target_id": partida, "personal_for": hueco}
    )


async def _entra(client, persona, token, barra=None):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(f"{ENLACES}/{token}/join", json=barra)


async def _detalle(client, ana, partida) -> dict:
    set_auth_cookies(client, ana["cookies"])
    r = await client.get(f"{PARTIDAS}/{partida}")
    assert r.status_code == 200, r.text
    return r.json()


def _golpes_de(detalle, participante) -> dict:
    return next(s for s in detalle["participant_strokes"] if s["participant_id"] == participante)


async def _en_juego_con_un_hoyo(client, ana, partida, hueco):
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(f"{PARTIDAS}/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]})
    assert r.status_code == 200, r.text
    r = await client.post(
        f"{PARTIDAS}/{partida}/participants/{hueco}/holes/1/score", json={"score": 5}
    )
    assert r.status_code == 200, r.text


class TestElEnlaceDeCadaHueco:
    async def test_creator_gets_the_same_personal_link_twice(self, client: AsyncClient):
        """W1"""
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)

        primero = await _enlace(client, ana, partida, hueco)
        segundo = await _enlace(client, ana, partida, hueco)

        assert primero.status_code == 200, primero.text
        assert primero.json()["id"] == segundo.json()["id"]
        assert (primero.json()["personal_for"], primero.json()["used_at"]) == (hueco, None)
        assert primero.json()["url"].endswith(f"/i/{primero.json()['token']}")

    async def test_link_of_a_friend_a_plain_guest_or_someone_elses_slot_is_404(
        self, client: AsyncClient
    ):
        """W2"""
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            f"{PARTIDAS}/{partida}/participants/guest",
            json={"first_name": "Eva", "last_name": "Gil"},
        )
        normal = next(p for p in r.json()["participants"] if p["first_name"] == "Eva")

        respuestas = [
            await _enlace(client, ana, partida, normal["participant_id"]),
            await _enlace(client, ana, partida, ana["user"]["id"]),
            await _enlace(client, bea, partida, hueco),
        ]

        assert [r.status_code for r in respuestas] == [404, 404, 404]
        assert {r.json()["error_code"] for r in respuestas} == {"INVITE_LINK_NOT_FOUND"}


class TestLaBarraAlEntrar:
    async def test_without_changing_the_tee_keeps_the_slot_playing_handicap(
        self, client: AsyncClient
    ):
        """W3"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        token = (await _enlace(client, ana, partida, hueco)).json()["token"]
        await _en_juego_con_un_hoyo(client, ana, partida, hueco)
        antes = _golpes_de(await _detalle(client, ana, partida), hueco)

        r = await _entra(client, juan, token)

        assert r.status_code == 200, r.text
        despues = await _detalle(client, ana, partida)
        suyo = next(p for p in despues["participants"] if p["user_id"] == juan["user"]["id"])
        assert (suyo["tee_color"], suyo["tee_gender"]) == ("WHITE", "MALE")
        assert (
            _golpes_de(despues, juan["user"]["id"])["playing_handicap"]
            == (antes["playing_handicap"])
        )

    async def test_changing_the_tee_recalculates_his_playing_handicap_and_strokes(
        self, client: AsyncClient
    ):
        """W4"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        token = (await _enlace(client, ana, partida, hueco)).json()["token"]
        await _en_juego_con_un_hoyo(client, ana, partida, hueco)
        antes = _golpes_de(await _detalle(client, ana, partida), hueco)

        r = await _entra(client, juan, token, {"tee_color": "YELLOW", "tee_gender": "MALE"})

        assert r.status_code == 200, r.text
        despues = await _detalle(client, ana, partida)
        suyo = next(p for p in despues["participants"] if p["user_id"] == juan["user"]["id"])
        assert (suyo["tee_color"], suyo["tee_gender"]) == ("YELLOW", "MALE")
        golpes = _golpes_de(despues, juan["user"]["id"])
        # Con 18,4 y el 95 % del Stableford: 21 golpes desde blancas (72,5 / 135) y 18 desde
        # amarillas (70,2 / 128)
        assert (antes["playing_handicap"], golpes["playing_handicap"]) == (21, 18)
        # El hoyo 1, ya anotado (índice 1), pasa de recibir 2 golpes a recibir 1
        assert (antes["strokes_by_hole"]["1"], golpes["strokes_by_hole"]["1"]) == (2, 1)
        hoyo_1 = [s for s in despues["hole_scores"] if s["participant_id"] == juan["user"]["id"]]
        assert [s["hole_number"] for s in hoyo_1] == [1]

    @pytest.mark.parametrize(
        ("barra", "codigo"),
        [
            ({"tee_color": "RED", "tee_gender": "FEMALE"}, "INVALID_TEE"),
            ({"tee_color": "YELLOW"}, None),
        ],
    )
    async def test_a_tee_the_course_does_not_have_or_half_a_tee_is_422(
        self, client: AsyncClient, barra, codigo
    ):
        """W5"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        token = (await _enlace(client, ana, partida, hueco)).json()["token"]

        r = await _entra(client, juan, token, barra)

        assert r.status_code == 422, r.text
        if codigo is not None:
            assert r.json()["error_code"] == codigo
        assert (await _enlace(client, ana, partida, hueco)).json()["used_at"] is None
        client.cookies.clear()
        assert (await client.get(f"{ENLACES}/{token}")).json()["state"] == "OPEN"


class TestUnSoloUso:
    async def test_used_link_says_so_to_the_creator_and_to_anyone_else(self, client: AsyncClient):
        """W6"""
        ana, juan, bea = [await _persona(client, n) for n in ("Ana", "Juan", "Bea")]
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        token = (await _enlace(client, ana, partida, hueco)).json()["token"]
        assert (await _entra(client, juan, token)).status_code == 200

        otra_vez = await _enlace(client, ana, partida, hueco)
        de_bea = await _entra(client, bea, token)

        assert otra_vez.json()["used_at"] is not None
        assert (de_bea.status_code, de_bea.json()["reason"]) == (409, "ALREADY_USED")

    async def test_release_and_new_link_lets_another_in_with_the_creator_tee(
        self, client: AsyncClient
    ):
        """W7"""
        ana, juan, bea = [await _persona(client, n) for n in ("Ana", "Juan", "Bea")]
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        viejo = (await _enlace(client, ana, partida, hueco)).json()
        r = await _entra(
            client, juan, viejo["token"], {"tee_color": "YELLOW", "tee_gender": "MALE"}
        )
        assert r.status_code == 200, r.text
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")
        assert r.status_code == 200, r.text

        set_auth_cookies(client, ana["cookies"])
        nuevo = (await client.post(f"{ENLACES}/{viejo['id']}/rotate")).json()
        client.cookies.clear()
        vista_vieja = (await client.get(f"{ENLACES}/{viejo['token']}")).json()
        vista_nueva = (await client.get(f"{ENLACES}/{nuevo['token']}")).json()
        entra = await _entra(client, bea, nuevo["token"])

        assert (nuevo["personal_for"], nuevo["used_at"]) == (hueco, None)
        assert vista_vieja["state"] == "REVOKED"
        assert (vista_nueva["state"], vista_nueva["tee_color"]) == ("OPEN", "WHITE")
        assert entra.status_code == 200, entra.text
        detalle = await _detalle(client, ana, partida)
        suya = next(p for p in detalle["participants"] if p["user_id"] == bea["user"]["id"])
        assert suya["tee_color"] == "WHITE"
