"""
El enlace personal de cada invitado por WhatsApp de una partida rápida, de punta a punta
sobre PostgreSQL (ADR-067, tabla del 14 dic 2026).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| W1   | Ana pide el enlace del hueco de Juan dos veces         | El mismo, personal, sin usar           |
| W2   | El de un amigo, un invitado normal o un hueco ajeno    | 404 INVITE_LINK_NOT_FOUND              |
| W3   | Juan entra en juego sin cambiar la barra               | Su hándicap de juego, el del hueco     |
| W4   | Juan entra sin empezar con otra barra                  | Su hándicap de juego, con la suya; la  |
|      |                                                        | vista previa decía que se podía        |
| W4b  | Juan entra en juego con otra barra / con la misma      | 409 TEE_LOCKED sin gastarlo (la vista  |
|      |                                                        | previa lo decía) / entra               |
| W5   | Una barra que el campo no tiene / solo el color        | 422 INVALID_TEE / 422; sin gastarlo    |
| W6   | Usado: Ana lo vuelve a pedir; Bea entra con él y lo ve | Con `used_at`; 409 ALREADY_USED; solo  |
|      |                                                        | USED, y la tarjeta genérica            |
| W7   | Ana libera a Juan y saca otro                          | El viejo, REVOKED; con el nuevo entra  |
|      |                                                        | Bea, con la barra que puso Ana         |
| W8   | Ana quita el hueco                                     | Su enlace, REVOKED                     |
| W9   | Ocupar falla tras gastarlo (sin hándicap)              | 400; el enlace sigue sin gastar        |
| W10  | Ana saca otro con Juan aún en el hueco                 | 404; ni anula ni crea                  |
| W11  | Con sesión, quien ya juega ve el enlace de otro hueco  | ALREADY_PLAYING                        |
| W12  | Una barra con el enlace de grupo de un torneo          | 422 TEE_ONLY_WITH_PERSONAL_LINK        |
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

    async def test_changing_the_tee_before_starting_recalculates_his_playing_handicap(
        self, client: AsyncClient
    ):
        """W4"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        token = (await _enlace(client, ana, partida, hueco)).json()["token"]
        antes = _golpes_de(await _detalle(client, ana, partida), hueco)
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{token}")).json()

        r = await _entra(client, juan, token, {"tee_color": "YELLOW", "tee_gender": "MALE"})

        assert vista["tee_editable"] is True
        assert r.status_code == 200, r.text
        despues = await _detalle(client, ana, partida)
        suyo = next(p for p in despues["participants"] if p["user_id"] == juan["user"]["id"])
        assert (suyo["tee_color"], suyo["tee_gender"]) == ("YELLOW", "MALE")
        # Con 18,4 y el 95 % del Stableford: 21 golpes desde blancas (72,5 / 135) y 18 desde
        # amarillas (70,2 / 128)
        assert antes["playing_handicap"] == 21
        assert _golpes_de(despues, juan["user"]["id"])["playing_handicap"] == 18

    async def test_in_play_another_tee_is_locked_and_the_same_one_enters(self, client: AsyncClient):
        """W4b"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        token = (await _enlace(client, ana, partida, hueco)).json()["token"]
        await _en_juego_con_un_hoyo(client, ana, partida, hueco)
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{token}")).json()

        otra = await _entra(client, juan, token, {"tee_color": "YELLOW", "tee_gender": "MALE"})
        sin_gastar = (await _enlace(client, ana, partida, hueco)).json()["used_at"]
        misma = await _entra(client, juan, token, {"tee_color": "WHITE", "tee_gender": "MALE"})

        assert (vista["state"], vista["tee_color"], vista["tee_editable"]) == (
            "OPEN",
            "WHITE",
            False,
        )
        assert (otra.status_code, otra.json()["error_code"]) == (409, "TEE_LOCKED")
        assert sin_gastar is None
        assert misma.status_code == 200, misma.text
        despues = await _detalle(client, ana, partida)
        suyo = next(p for p in despues["participants"] if p["user_id"] == juan["user"]["id"])
        assert suyo["tee_color"] == "WHITE"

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
        # Media barra la frena la validación del cuerpo, antes de mirar el campo
        assert r.json().get("error_code") == codigo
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

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{token}")).json()
        tarjeta = await client.get(f"{ENLACES}/{token}/card")

        assert otra_vez.json()["used_at"] is not None
        assert (de_bea.status_code, de_bea.json()["reason"]) == (409, "ALREADY_USED")
        assert vista["state"] == "USED"
        assert (vista["inviter_name"], vista["course_name"], vista["date"]) == (None, None, None)
        assert f"/i/{token}" not in tarjeta.text and "Personal" not in tarjeta.text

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


async def _enlaces_de(partida) -> list:
    from tests.conftest import sql_en_la_bd_de_test

    filas = await sql_en_la_bd_de_test(
        "select id, revoked_at, used_at from invite_links "
        "where target_id = :m or parent_target_id = :m order by created_at",
        m=partida,
    )
    return [(str(f.id), f.revoked_at is not None, f.used_at is not None) for f in filas.all()]


class TestLoQueDijoLaRevision:
    async def test_removing_the_slot_revokes_its_link(self, client: AsyncClient):
        """W8"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        token = (await _enlace(client, ana, partida, hueco)).json()["token"]

        set_auth_cookies(client, ana["cookies"])
        r = await client.delete(f"{PARTIDAS}/{partida}/participants/{hueco}")
        entra = await _entra(client, juan, token)
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{token}")).json()

        assert r.status_code == 200, r.text
        assert (entra.status_code, entra.json()["reason"]) == (409, "REVOKED")
        assert vista["state"] == "REVOKED"

    async def test_a_failed_claim_leaves_the_link_unspent(self, client: AsyncClient):
        """W9"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida, handicap=None)
        token = (await _enlace(client, ana, partida, hueco)).json()["token"]

        r = await _entra(client, juan, token)

        assert (r.status_code, r.json()["error_code"]) == (400, "HANDICAP_REQUIRED")
        assert [(revocado, usado) for _, revocado, usado in await _enlaces_de(partida)] == [
            (False, False)
        ]
        assert hueco in [
            p["participant_id"]
            for p in (await _detalle(client, ana, partida))["participants"]
            if p["reserved_for_link"]
        ]

    async def test_rotating_while_he_is_in_the_slot_is_404(self, client: AsyncClient):
        """W10"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida = await _partida(client, ana)
        hueco = await _hueco(client, ana, partida)
        enlace = (await _enlace(client, ana, partida, hueco)).json()
        assert (await _entra(client, juan, enlace["token"])).status_code == 200
        antes = await _enlaces_de(partida)

        set_auth_cookies(client, ana["cookies"])
        r = await client.post(f"{ENLACES}/{enlace['id']}/rotate")

        assert (r.status_code, r.json()["error_code"]) == (404, "INVITE_LINK_NOT_FOUND")
        assert await _enlaces_de(partida) == antes

    async def test_a_player_sees_another_slot_link_as_already_playing(self, client: AsyncClient):
        """W11"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida = await _partida(client, ana)
        de_juan = (await _enlace(client, ana, partida, await _hueco(client, ana, partida))).json()
        otro = await _hueco(client, ana, partida, "Luis")
        de_luis = (await _enlace(client, ana, partida, otro)).json()
        assert (await _entra(client, juan, de_juan["token"])).status_code == 200

        set_auth_cookies(client, juan["cookies"])
        vista = (await client.get(f"{ENLACES}/{de_luis['token']}")).json()
        entra = await _entra(client, juan, de_luis["token"])

        assert vista["state"] == "ALREADY_PLAYING"
        assert (entra.status_code, entra.json()["reason"]) == (409, "ALREADY_PLAYING")

    async def test_a_tee_with_a_tournament_link_is_422(self, client: AsyncClient):
        """W12"""
        from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import _torneo

        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        set_auth_cookies(client, ana["cookies"])
        token = (
            await client.post(
                ENLACES, json={"target_kind": "COMPETITION", "target_id": torneo["id"]}
            )
        ).json()["token"]

        r = await _entra(client, bea, token, {"tee_color": "WHITE", "tee_gender": "MALE"})

        assert (r.status_code, r.json()["error_code"]) == (422, "TEE_ONLY_WITH_PERSONAL_LINK")
