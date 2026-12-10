"""
Huecos reservados de una partida rápida, de punta a punta sobre PostgreSQL (ADR-066).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| R1   | Crear sin empezar y empezar cuando quiera el creador   | PENDING; empieza con el hueco libre    |
| H1   | Reservar, ver el enlace y ocuparlo sin empezar         | «¿Eres Juan?»; es él, con su hueco     |
| H2   | Ocuparlo en juego con un hoyo anotado                  | El hoyo es suyo; anota él; el creador  |
|      |                                                        | deja de cubrirle; aviso al creador     |
| H3   | Ocuparlo terminada                                     | Su resultado en su sitio, sin alerta;  |
|      |                                                        | cuenta en sus estadísticas             |
| H4   | Liberarlo terminada                                    | Vuelve Juan con su hoyo; lo suyo se    |
|      |                                                        | retira; ya no la ve ni vuelve a entrar |
| H5   | Ocupado, ya juega, enlace de torneo                    | 409 SLOT_TAKEN / ALREADY_PLAYING /     |
|      |                                                        | CLOSED                                 |
| H6   | Liberar sin ser el creador / uno sin hueco             | 403 / 409 SLOT_NOT_CLAIMED             |
| H7   | Sin sesión                                             | 401                                    |
| D3   | Quien ocupó el hueco se va él solo / le quita el       | Vuelve el hueco; él puede volver /     |
|      | creador, sin empezar                                   | 409 CLOSED                             |
| D5   | Hueco solo con el nombre                               | «Juan»; un invitado normal, 422        |
"""

import uuid

import pytest
from httpx import AsyncClient

from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.settings import Settings
from tests.ayudas_de_la_cola import hexadecimal
from tests.conftest import (
    create_admin_user,
    create_authenticated_user,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import _torneo
from tests.integration.api.v1.test_quick_match_endpoints import _create_approved_golf_course

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "P@ssw0rd123!"
ENLACES = "/api/v1/invite-links"
PARTIDAS = "/api/v1/quick-matches"


@pytest.fixture(autouse=True)
def push_encendido(monkeypatch):
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))


async def _persona(client, nombre) -> dict:
    return await create_authenticated_user(
        client, f"hue_{nombre.lower()}_{uuid.uuid4().hex[:6]}@test.com", CLAVE, nombre, "Hueco"
    )


async def _partida_con_hueco(client, ana) -> tuple[str, str, str]:
    """La partida de Ana (Stableford), el hueco de «Juan Pérez» y el token de su enlace."""
    admin = await create_admin_user(
        client, f"hue_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Hueco"
    )
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(PARTIDAS, json={"golf_course_id": campo, "scoring_format": "STABLEFORD"})
    assert r.status_code == 201, r.text
    partida = r.json()["id"]
    r = await client.post(
        f"{PARTIDAS}/{partida}/participants/guest",
        json={
            "first_name": "Juan",
            "last_name": "Pérez",
            "handicap": 18.4,
            "reserved_for_link": True,
        },
    )
    assert r.status_code == 201, r.text
    hueco = next(p for p in r.json()["participants"] if p["is_guest"])
    assert hueco["reserved_for_link"] is True and hueco["claimed"] is False
    r = await client.post(ENLACES, json={"target_kind": "QUICK_MATCH", "target_id": partida})
    assert r.status_code == 200, r.text
    return partida, hueco["participant_id"], r.json()["token"]


async def _con_token(client, persona) -> None:
    """Un móvil con avisos: sin él no se encola ninguna alerta."""
    set_auth_cookies(client, persona["cookies"])
    r = await client.put(
        "/api/v1/users/me/push-token",
        json={"platform": "IOS", "token": hexadecimal(persona["user"]["first_name"])},
    )
    assert r.status_code in (200, 204), r.text


async def _ocupa(client, persona, token, hueco):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(f"{ENLACES}/{token}/claim", json={"participant_id": hueco})


async def _empieza(client, ana, partida):
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(f"{PARTIDAS}/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]})
    assert r.status_code == 200, r.text


async def _anota_al_hueco(client, ana, partida, hueco, hoyos=range(1, 2), golpes=5):
    set_auth_cookies(client, ana["cookies"])
    for hoyo in hoyos:
        r = await client.post(
            f"{PARTIDAS}/{partida}/participants/{hueco}/holes/{hoyo}/score", json={"score": golpes}
        )
        assert r.status_code == 200, r.text


async def _detalle(client, persona, partida):
    set_auth_cookies(client, persona["cookies"])
    return await client.get(f"{PARTIDAS}/{partida}")


class TestOcuparUnHueco:
    async def test_pending_match_starts_when_creator_wants_with_open_slot(
        self, client: AsyncClient
    ):
        """
        Given: la partida de Ana, creada sin empezar, con el hueco de Juan sin ocupar
        When: Ana la empieza cuando quiere
        Then: estaba PENDING y empieza, con Juan como invitado anotado por ella (R1)
        """
        ana = await _persona(client, "Ana")
        partida, hueco, _ = await _partida_con_hueco(client, ana)
        antes = (await _detalle(client, ana, partida)).json()

        await _empieza(client, ana, partida)

        despues = (await _detalle(client, ana, partida)).json()
        assert antes["status"] == "PENDING" and despues["status"] == "IN_PROGRESS"
        (de_ana,) = despues["scoring_assignments"]
        assert hueco in de_ana["covered_participant_ids"]

    async def test_preview_lists_slot_and_claim_makes_him_the_player(self, client: AsyncClient):
        """
        Given: el hueco de Juan en la partida de Ana, sin empezar
        When: se ve el enlace sin sesión y Juan lo ocupa
        Then: la vista lo lista; Juan es el jugador del hueco y Ana lo ve; ya no se lista (H1)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{token}")).json()
        r = await _ocupa(client, juan, token, hueco)
        client.cookies.clear()
        despues = (await client.get(f"{ENLACES}/{token}")).json()

        assert vista["reserved_slots"] == [{"participant_id": hueco, "name": "Juan Pérez"}]
        assert r.status_code == 200, r.text
        assert r.json() == {
            "target_kind": "QUICK_MATCH",
            "target_id": partida,
            "already_in": False,
        }
        detalle = (await _detalle(client, ana, partida)).json()
        suyo = next(p for p in detalle["participants"] if p["user_id"] == juan["user"]["id"])
        assert (suyo["claimed"], suyo["slot_name"], suyo["joined_via_link"]) == (
            True,
            "Juan Pérez",
            True,
        )
        assert not any(p["is_guest"] for p in detalle["participants"])
        assert despues["reserved_slots"] == []
        otra_vez = await _ocupa(client, juan, token, hueco)
        assert otra_vez.json()["already_in"] is True

    async def test_claim_in_progress_takes_scores_and_scores_himself(self, client: AsyncClient):
        """
        Given: la partida en juego, con el hoyo 1 de Juan anotado por Ana
        When: Juan ocupa su hueco
        Then: el hoyo es suyo; anota él (el reparto ya no se lo da a Ana) y puede anotar
              el 2; Ana recibe su aviso con el nombre del hueco (H2)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        await _con_token(client, ana)
        await _empieza(client, ana, partida)
        await _anota_al_hueco(client, ana, partida, hueco)

        r = await _ocupa(client, juan, token, hueco)
        assert r.status_code == 200, r.text
        set_auth_cookies(client, juan["cookies"])
        propio = await client.post(f"{PARTIDAS}/{partida}/holes/2/score", json={"score": 4})

        assert propio.status_code == 200, propio.text
        detalle = (await _detalle(client, juan, partida)).json()
        de_juan = sorted(
            (s["hole_number"], s["score"])
            for s in detalle["hole_scores"]
            if s["participant_id"] == juan["user"]["id"]
        )
        assert de_juan == [(1, 5), (2, 4)]
        reparto = {
            a["scorer_participant_id"]: a["covered_participant_ids"]
            for a in detalle["scoring_assignments"]
        }
        assert reparto == {
            ana["user"]["id"]: [ana["user"]["id"]],
            juan["user"]["id"]: [juan["user"]["id"]],
        }
        aviso = (
            await sql_en_la_bd_de_test(
                "select payload from activity_events where user_id = :u "
                "and type = 'INVITE_LINK_SLOT_CLAIMED'",
                u=ana["user"]["id"],
            )
        ).one()
        assert aviso.payload["slot_name"] == "Juan Pérez"
        alerta = (
            await sql_en_la_bd_de_test(
                "select reason, group_key, actor_id from push_outbox "
                "where user_id = :u and kind = 'ALERT'",
                u=ana["user"]["id"],
            )
        ).one()
        assert alerta.reason == "INVITE_LINK_SLOT_CLAIMED"
        assert alerta.group_key == f"INVITE_LINK_SLOT_CLAIMED:{partida}"
        assert str(alerta.actor_id) == juan["user"]["id"]

    async def test_claim_finished_publishes_in_place_quietly_and_counts_in_stats(
        self, client: AsyncClient
    ):
        """
        Given: la partida terminada, con los 18 hoyos de Juan anotados por Ana, y su
              resultado ya publicado para Ana
        When: Juan ocupa su hueco
        Then: su resultado sale con la fecha del de Ana, sin alerta para él ni para Ana;
              la partida cuenta en sus estadísticas (H3)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        await _con_token(client, ana)
        await _con_token(client, juan)
        await _empieza(client, ana, partida)
        await _anota_al_hueco(client, ana, partida, hueco, range(1, 19), 4)
        set_auth_cookies(client, ana["cookies"])
        for hoyo in range(1, 19):
            await client.post(f"{PARTIDAS}/{partida}/holes/{hoyo}/score", json={"score": 5})
        assert (await client.post(f"{PARTIDAS}/{partida}/complete")).status_code == 200
        alertas_antes = await _alertas(ana)

        r = await _ocupa(client, juan, token, hueco)

        assert r.status_code == 200, r.text
        publicados = (
            await sql_en_la_bd_de_test(
                "select user_id, published_at from activity_events where source_match_id = :m "
                "and type = 'QUICK_MATCH_FINISHED'",
                m=partida,
            )
        ).all()
        fechas = {str(f.user_id): f.published_at for f in publicados}
        assert set(fechas) == {ana["user"]["id"], juan["user"]["id"]}
        assert fechas[juan["user"]["id"]] == fechas[ana["user"]["id"]]
        # Con móvil y sin alertas: solo el número, de los dos
        assert await _alertas(juan) == 0
        assert await _alertas(ana) == alertas_antes
        assert await _numeros(juan) > 0
        assert await _numeros(ana) > 0
        set_auth_cookies(client, juan["cookies"])
        stats = (await client.get("/api/v1/users/me/stats")).json()
        assert stats["rounds_played"] == 1

    async def test_release_finished_slot_returns_guest_and_withdraws(self, client: AsyncClient):
        """
        Given: Juan en el hueco de una partida terminada, con su resultado publicado
        When: Ana lo libera
        Then: vuelve «Juan Pérez» con su hoyo; lo de Juan se retira; Juan ya no la ve ni
              puede volver con el enlace (H4)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        await _empieza(client, ana, partida)
        await _anota_al_hueco(client, ana, partida, hueco)
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"{PARTIDAS}/{partida}/complete")).status_code == 200
        assert (await _ocupa(client, juan, token, hueco)).status_code == 200

        set_auth_cookies(client, ana["cookies"])
        r = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")

        assert r.status_code == 200, r.text
        de_nuevo = next(p for p in r.json()["participants"] if p["is_guest"])
        assert (de_nuevo["participant_id"], de_nuevo["reserved_for_link"]) == (hueco, True)
        detalle = (await _detalle(client, ana, partida)).json()
        assert [s["participant_id"] for s in detalle["hole_scores"]] == [hueco]
        suyos = await sql_en_la_bd_de_test(
            "select count(*) from activity_events where source_match_id = :m and user_id = :u",
            m=partida,
            u=juan["user"]["id"],
        )
        assert suyos.scalar() == 0
        assert (await _detalle(client, juan, partida)).status_code in (403, 404)
        otra_vez = await _ocupa(client, juan, token, hueco)
        assert otra_vez.status_code == 409
        assert otra_vez.json()["reason"] == "CLOSED"


async def _numeros(persona) -> int:
    fila = await sql_en_la_bd_de_test(
        "select count(*) from push_outbox where user_id = :u and kind = 'BADGE'",
        u=persona["user"]["id"],
    )
    return int(fila.scalar())


async def _alertas(persona) -> int:
    fila = await sql_en_la_bd_de_test(
        "select count(*) from push_outbox where user_id = :u and kind = 'ALERT'",
        u=persona["user"]["id"],
    )
    return int(fila.scalar())


class TestLoQueNoSePuede:
    async def test_taken_already_playing_and_tournament_link(self, client: AsyncClient):
        """
        Given: el hueco de Juan ya ocupado por él; Bea dentro; el enlace de un torneo
        When: Carla intenta ocuparlo, Bea ocupar otro y alguien un hueco con el del torneo
        Then: 409 SLOT_TAKEN, ALREADY_PLAYING y CLOSED (H5)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        bea, carla = await _persona(client, "Bea"), await _persona(client, "Carla")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            f"{PARTIDAS}/{partida}/participants/guest",
            json={"first_name": "Luis", "last_name": "Gil", "reserved_for_link": True},
        )
        otro = next(p for p in r.json()["participants"] if p["name"] == "Luis Gil")
        assert (await _ocupa(client, juan, token, hueco)).status_code == 200
        set_auth_cookies(client, bea["cookies"])
        assert (await client.post(f"{ENLACES}/{token}/join")).status_code == 200
        torneo = await _torneo(client, ana)
        set_auth_cookies(client, ana["cookies"])
        del_torneo = (
            await client.post(
                ENLACES, json={"target_kind": "COMPETITION", "target_id": torneo["id"]}
            )
        ).json()["token"]

        ocupado = await _ocupa(client, carla, token, hueco)
        ya_juega = await _ocupa(client, bea, token, otro["participant_id"])
        con_torneo = await _ocupa(client, carla, del_torneo, hueco)

        assert [r.status_code for r in (ocupado, ya_juega, con_torneo)] == [409, 409, 409]
        assert [r.json()["reason"] for r in (ocupado, ya_juega, con_torneo)] == [
            "SLOT_TAKEN",
            "ALREADY_PLAYING",
            "CLOSED",
        ]
        assert ocupado.json()["error_code"] == "INVITE_LINK_NOT_AVAILABLE"

    async def test_release_by_other_player_or_unclaimed_slot(self, client: AsyncClient):
        """
        Given: Juan en su hueco
        When: Juan intenta liberarse, y Ana libera a quien no ocupó hueco (ella misma)
        Then: 403; 409 SLOT_NOT_CLAIMED (H6)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        assert (await _ocupa(client, juan, token, hueco)).status_code == 200

        set_auth_cookies(client, juan["cookies"])
        suyo = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")
        set_auth_cookies(client, ana["cookies"])
        sin_hueco = await client.post(
            f"{PARTIDAS}/{partida}/participants/{ana['user']['id']}/release"
        )

        assert suyo.status_code == 403, suyo.text
        assert sin_hueco.status_code == 409, sin_hueco.text
        assert sin_hueco.json()["error_code"] == "SLOT_NOT_CLAIMED"

    async def test_claim_without_session_is_401(self, client: AsyncClient):
        """
        Given: un enlace con su hueco
        When: alguien sin sesión intenta ocuparlo
        Then: 401 (H7)
        """
        ana = await _persona(client, "Ana")
        _, hueco, token = await _partida_con_hueco(client, ana)
        client.cookies.clear()

        r = await client.post(f"{ENLACES}/{token}/claim", json={"participant_id": hueco})

        assert r.status_code == 401, r.text


class TestLasDecisionesDeLaTarde:
    async def test_leaving_or_being_removed_brings_the_slot_back(self, client: AsyncClient):
        """
        Given: Juan en su hueco, sin empezar
        When: se va él solo, lo vuelve a ocupar, y luego le quita Ana con el botón normal
        Then: vuelve el hueco las dos veces; tras irse él, lo ocupa otra vez; tras
              quitarle Ana, 409 CLOSED (D3)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        ruta = f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}"
        assert (await _ocupa(client, juan, token, hueco)).status_code == 200

        set_auth_cookies(client, juan["cookies"])
        se_va = await client.delete(ruta)
        vuelve = await _ocupa(client, juan, token, hueco)
        set_auth_cookies(client, ana["cookies"])
        quitado = await client.delete(ruta)
        otra_vez = await _ocupa(client, juan, token, hueco)

        assert se_va.status_code == 200, se_va.text
        assert [p["participant_id"] for p in se_va.json()["participants"] if p["is_guest"]] == [
            hueco
        ]
        assert vuelve.status_code == 200, vuelve.text
        assert quitado.status_code == 200, quitado.text
        assert any(p["reserved_for_link"] for p in quitado.json()["participants"])
        assert (otra_vez.status_code, otra_vez.json()["reason"]) == (409, "CLOSED")

    async def test_slot_with_first_name_only(self, client: AsyncClient):
        """
        Given: la partida de Ana
        When: reserva «Luis» sin apellido, y añade un invitado normal sin apellido
        Then: el hueco se llama «Luis» en la partida y en el enlace; el invitado, 422 (D5)
        """
        ana = await _persona(client, "Ana")
        partida, _, token = await _partida_con_hueco(client, ana)
        set_auth_cookies(client, ana["cookies"])

        hueco = await client.post(
            f"{PARTIDAS}/{partida}/participants/guest",
            json={"first_name": "Luis", "reserved_for_link": True},
        )
        normal = await client.post(
            f"{PARTIDAS}/{partida}/participants/guest", json={"first_name": "Eva"}
        )
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{token}")).json()

        assert hueco.status_code == 201, hueco.text
        assert "Luis" in [p["name"] for p in hueco.json()["participants"]]
        assert normal.status_code == 422, normal.text
        assert "Luis" in [h["name"] for h in vista["reserved_slots"]]
