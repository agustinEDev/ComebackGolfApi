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
| N1   | Tarjeta de WhatsApp de una partida con huecos          | Sin nombres de huecos                  |
| N2   | En juego con huecos                                    | `state` CLOSED, `reserved_slots` sí    |
| N3   | Individual terminado: ocupar y liberar                 | El resultado de Ana nombra su cuenta y |
|      |                                                        | luego al invitado, en su sitio         |
| N4   | Liberar en juego a quien anotaba                       | Reparto recalculado; se sigue anotando |
|      |                                                        | al invitado; lo que él apuntó se lee   |
| N5   | Crear y empezar con un hueco                           | En juego, con el hueco libre           |
| N6   | Terminada hace más de 48 h, por la ruta del enlace     | 409 CLOSED                             |
| C1   | Liberar mientras se publica lo de quien ocupó          | No se le escribe nada                  |
| C2   | Ocupar sin hándicap un Stableford sin empezar          | 400 HANDICAP_REQUIRED                  |
| C3   | Liberar en una reabierta                               | Se va su «reabierta»                   |
"""

import re
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from main import app as fastapi_app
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

        # Sin sesión, el nombre y la inicial del apellido; y `state` sigue siendo solo «hay
        # plaza libre» (decisiones del dueño)
        assert vista["reserved_slots"] == [{"participant_id": hueco, "name": "Juan P."}]
        assert vista["state"] == "OPEN"
        assert r.status_code == 200, r.text
        assert r.json() == {
            "target_kind": "QUICK_MATCH",
            "target_id": partida,
            "already_in": False,
            "pending_approval": False,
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
        Then: su resultado sale con la fecha del de Ana, sin alerta para él; a Ana solo le
              suena que ocupó su hueco; la partida cuenta en sus estadísticas (H3)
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
        # A Juan, solo el número; a Ana le suena que alguien ocupó el hueco (por si es un
        # impostor), nada más (decisión del dueño)
        assert await _alertas(juan) == 0
        assert await _alertas(ana) == alertas_antes + 1
        assert await _motivos_de_alertas(ana) == ["INVITE_LINK_SLOT_CLAIMED"]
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
        tenia = await sql_en_la_bd_de_test(
            "select count(*) from activity_events where source_match_id = :m and user_id = :u "
            "and type = 'QUICK_MATCH_FINISHED'",
            m=partida,
            u=juan["user"]["id"],
        )
        # Ocuparlo le publicó su resultado: lo que sigue prueba que se retira
        assert tenia.scalar() == 1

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


async def _motivos_de_alertas(persona) -> list[str]:
    filas = await sql_en_la_bd_de_test(
        "select reason from push_outbox where user_id = :u and kind = 'ALERT'",
        u=persona["user"]["id"],
    )
    return [f.reason for f in filas.all()]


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


class TestRevisionDeLaRama:
    async def test_card_never_paints_slot_names(self, client: AsyncClient):
        """
        Given: la partida de Ana con el hueco «Juan Pérez»
        When: un rastreador pide la tarjeta de WhatsApp
        Then: ni «Juan» ni «Pérez» en el HTML (N1)
        """
        ana = await _persona(client, "Ana")
        _, _, token = await _partida_con_hueco(client, ana)
        client.cookies.clear()

        r = await client.get(f"{ENLACES}/{token}/card")
        html = r.text

        # La tarjeta de ESTE enlace (no la genérica): si no, no nombrar a nadie no probaría nada
        assert r.status_code == 200, r.text
        og_url = re.search(r'<meta property="og:url" content="([^"]+)">', html)
        assert og_url is not None and og_url.group(1).endswith(f"/i/{token}"), html
        assert "Juan" not in html and "Pérez" not in html and "P&#233;rez" not in html

    async def test_in_play_preview_is_closed_but_lists_slots(self, client: AsyncClient):
        """
        Given: la partida de Ana empezada, con el hueco de Juan libre
        When: se ve el enlace
        Then: `state` CLOSED (no hay plaza libre) y el hueco, para ocuparlo (N2)
        """
        ana = await _persona(client, "Ana")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        await _empieza(client, ana, partida)
        client.cookies.clear()

        vista = (await client.get(f"{ENLACES}/{token}")).json()

        assert vista["state"] == "CLOSED"
        assert [h["participant_id"] for h in vista["reserved_slots"]] == [hueco]

    async def test_singles_result_follows_who_holds_the_slot(self, client: AsyncClient):
        """
        Given: un individual de Ana contra el hueco «Juan Pérez», terminado y publicado
        When: Juan lo ocupa, y después Ana lo libera
        Then: el resultado de Ana nombra su cuenta y luego otra vez al invitado, con el
              mismo evento y la misma fecha; a Ana solo le suena que lo ocuparon (N3)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        admin = await create_admin_user(
            client, f"hue_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Hueco"
        )
        campo = await _create_approved_golf_course(client, admin, ana)
        set_auth_cookies(client, ana["cookies"])
        partida = (
            await client.post(PARTIDAS, json={"golf_course_id": campo, "match_format": "SINGLES"})
        ).json()["id"]
        r = await client.post(
            f"{PARTIDAS}/{partida}/participants/guest",
            json={"first_name": "Juan", "last_name": "Pérez", "reserved_for_link": True},
        )
        hueco = next(p for p in r.json()["participants"] if p["is_guest"])["participant_id"]
        token = (
            await client.post(ENLACES, json={"target_kind": "QUICK_MATCH", "target_id": partida})
        ).json()["token"]
        await _con_token(client, ana)
        await _empieza(client, ana, partida)
        await _anota_al_hueco(client, ana, partida, hueco, range(1, 19), 5)
        set_auth_cookies(client, ana["cookies"])
        for hoyo in range(1, 19):
            await client.post(f"{PARTIDAS}/{partida}/holes/{hoyo}/score", json={"score": 4})
        assert (await client.post(f"{PARTIDAS}/{partida}/complete")).status_code == 200
        antes = await _resultado_de(ana, partida)
        alertas = await _alertas(ana)

        assert (await _ocupa(client, juan, token, hueco)).status_code == 200
        ocupado = await _resultado_de(ana, partida)
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")
        assert r.status_code == 200, r.text
        liberado = await _resultado_de(ana, partida)

        assert antes.payload["opponents"] == [{"user_id": None, "name": "Juan Pérez"}]
        assert ocupado.payload["opponents"] == [{"user_id": juan["user"]["id"], "name": None}]
        assert liberado.payload["opponents"] == [{"user_id": None, "name": "Juan Pérez"}]
        assert {(e.id, e.published_at) for e in (antes, ocupado, liberado)} == {
            (antes.id, antes.published_at)
        }
        # Solo le suena que ocuparon su hueco; reescribir su resultado no suena
        assert await _alertas(ana) == alertas + 1

    async def test_release_in_play_of_a_scorer_keeps_scoring_going(self, client: AsyncClient):
        """
        Given: Juan en su hueco en juego (anota él) y con su hoyo 1 apuntado por él
        When: Ana lo libera
        Then: Ana vuelve a cubrir al invitado y le anota el 2; el detalle se lee, y el
              hoyo 1 sigue diciendo que lo apuntó Juan (N4)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        await _empieza(client, ana, partida)
        assert (await _ocupa(client, juan, token, hueco)).status_code == 200
        set_auth_cookies(client, juan["cookies"])
        assert (
            await client.post(f"{PARTIDAS}/{partida}/holes/1/score", json={"score": 4})
        ).status_code == 200

        set_auth_cookies(client, ana["cookies"])
        r = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")
        assert r.status_code == 200, r.text
        await _anota_al_hueco(client, ana, partida, hueco, range(2, 3), 6)
        detalle = (await _detalle(client, ana, partida)).json()

        reparto = {
            a["scorer_participant_id"]: a["covered_participant_ids"]
            for a in detalle["scoring_assignments"]
        }
        assert reparto == {ana["user"]["id"]: [ana["user"]["id"], hueco]}
        golpes = {s["hole_number"]: s for s in detalle["hole_scores"]}
        assert golpes[1]["participant_id"] == hueco
        assert golpes[1]["recorded_by_participant_id"] == juan["user"]["id"]
        assert golpes[2]["recorded_by_participant_id"] == ana["user"]["id"]

    async def test_create_and_start_with_a_slot(self, client: AsyncClient):
        """
        Given: Ana crea y empieza de una vez con el hueco «Juan», solo con el nombre
        When: se crea
        Then: en juego, con el hueco libre, y el enlace lo lista para ocuparlo (N5)
        """
        ana = await _persona(client, "Ana")
        admin = await create_admin_user(
            client, f"hue_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Hueco"
        )
        campo = await _create_approved_golf_course(client, admin, ana)
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            f"{PARTIDAS}/start",
            json={
                "quick_match_id": str(uuid.uuid4()),
                "golf_course_id": campo,
                "scoring_format": "STABLEFORD",
                "participants": [
                    {"kind": "GUEST", "first_name": "Juan", "reserved_for_link": True}
                ],
                "scorer_user_ids": [ana["user"]["id"]],
            },
        )
        assert r.status_code in (200, 201), r.text
        cuerpo = r.json()
        partida = cuerpo.get("quick_match", cuerpo)
        token = (
            await client.post(
                ENLACES, json={"target_kind": "QUICK_MATCH", "target_id": partida["id"]}
            )
        ).json()["token"]
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{token}")).json()

        assert partida["status"] == "IN_PROGRESS"
        assert [p["name"] for p in partida["participants"] if p["reserved_for_link"]] == ["Juan"]
        assert [h["name"] for h in vista["reserved_slots"]] == ["Juan"]

    async def test_claim_after_48_hours_through_the_link_is_closed(self, client: AsyncClient):
        """
        Given: la partida de Ana terminada hace 48 h y 1 minuto (aún reabrible), hueco libre
        When: Juan intenta ocuparlo con el enlace
        Then: 409 INVITE_LINK_NOT_AVAILABLE con CLOSED, y el enlace ya no lo lista (N6)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        await _empieza(client, ana, partida)
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"{PARTIDAS}/{partida}/complete")).status_code == 200
        await sql_en_la_bd_de_test(
            "update quick_matches set finished_at = timezone('utc', now()) "
            "- interval '48 hours 1 minute' where id = :id",
            id=partida,
        )

        r = await _ocupa(client, juan, token, hueco)
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{token}")).json()

        assert r.status_code == 409, r.text
        assert (r.json()["error_code"], r.json()["reason"]) == (
            "INVITE_LINK_NOT_AVAILABLE",
            "CLOSED",
        )
        assert vista["reserved_slots"] == []
        # El plazo de ocupar se expone aparte del de reabrir (decisión del dueño, 12 dic)
        set_auth_cookies(client, ana["cookies"])
        detalle = (await client.get(f"{PARTIDAS}/{partida}")).json()
        assert detalle["can_reopen"] is True
        assert detalle["slots_claimable_until"] < detalle["reopen_until"]


async def _resultado_de(persona, partida):
    return (
        await sql_en_la_bd_de_test(
            "select id, payload, published_at from activity_events where user_id = :u "
            "and source_match_id = :m and type = 'QUICK_MATCH_FINISHED'",
            u=persona["user"]["id"],
            m=partida,
        )
    ).one()


class TestCodeReview:
    async def test_release_while_publishing_the_claimer_writes_nothing_for_him(
        self, client: AsyncClient, monkeypatch
    ):
        """
        Given: la partida de Ana terminada, con el hueco de Juan
        When: Juan lo ocupa y, mientras se publica lo suyo (ya calculado, sin escribir),
              Ana lo libera
        Then: Juan no tiene nada de esa partida en Actividad y no está en ella (C1)
        """
        from src.modules.social.application.use_cases import (
            publish_quick_match_result_use_case as modulo,
        )

        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        await _empieza(client, ana, partida)
        await _anota_al_hueco(client, ana, partida, hueco, range(1, 19), 4)
        set_auth_cookies(client, ana["cookies"])
        for hoyo in range(1, 19):
            await client.post(f"{PARTIDAS}/{partida}/holes/{hoyo}/score", json={"score": 5})
        assert (await client.post(f"{PARTIDAS}/{partida}/complete")).status_code == 200
        original = modulo.stamp_for_publication
        liberados: list = []

        async def _y_ana_le_libera(user_uow, eventos, published_at=None):
            if not liberados and any(str(e.user_id.value) == juan["user"]["id"] for e in eventos):
                async with AsyncClient(
                    transport=ASGITransport(app=fastapi_app),
                    base_url="http://test",
                    headers={"X-Test-Client-ID": f"hue-{uuid.uuid4()}"},
                    cookies=ana["cookies"],
                ) as de_ana:
                    liberados.append(
                        await de_ana.post(
                            f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release"
                        )
                    )
            return await original(user_uow, eventos, published_at)

        monkeypatch.setattr(modulo, "stamp_for_publication", _y_ana_le_libera)

        r = await _ocupa(client, juan, token, hueco)

        assert r.status_code == 200, r.text
        assert liberados and liberados[0].status_code == 200, liberados
        suyos = await sql_en_la_bd_de_test(
            "select count(*) from activity_events where source_match_id = :m and user_id = :u",
            m=partida,
            u=juan["user"]["id"],
        )
        assert suyos.scalar() == 0
        assert (await _detalle(client, juan, partida)).status_code in (403, 404)

    async def test_claim_pending_stableford_without_any_handicap(self, client: AsyncClient):
        """
        Given: un Stableford sin empezar con el hueco «Luis», sin hándicap
        When: lo ocupa Juan, sin hándicap en su cuenta
        Then: 400 HANDICAP_REQUIRED, con el texto de siempre (C2)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, _, token = await _partida_con_hueco(client, ana)
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            f"{PARTIDAS}/{partida}/participants/guest",
            json={"first_name": "Luis", "reserved_for_link": True},
        )
        luis = next(p for p in r.json()["participants"] if p["name"] == "Luis")

        r = await _ocupa(client, juan, token, luis["participant_id"])

        assert r.status_code == 400, r.text
        assert r.json()["error_code"] == "HANDICAP_REQUIRED"

    async def test_release_in_a_reopened_match_withdraws_his_reopened_notice(
        self, client: AsyncClient
    ):
        """
        Given: Juan ocupó el hueco de una terminada y Ana la reabrió (Juan tiene su aviso)
        When: Ana lo libera
        Then: no le queda nada de esa partida, tampoco la «reabierta» (C3)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        await _empieza(client, ana, partida)
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"{PARTIDAS}/{partida}/complete")).status_code == 200
        assert (await _ocupa(client, juan, token, hueco)).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"{PARTIDAS}/{partida}/reopen")).status_code == 200
        reabierta = await sql_en_la_bd_de_test(
            "select count(*) from activity_events where source_match_id = :m and user_id = :u "
            "and type = 'QUICK_MATCH_REOPENED'",
            m=partida,
            u=juan["user"]["id"],
        )
        assert reabierta.scalar() == 1

        set_auth_cookies(client, ana["cookies"])
        r = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")

        assert r.status_code == 200, r.text
        suyos = await sql_en_la_bd_de_test(
            "select count(*) from activity_events where source_match_id = :m and user_id = :u",
            m=partida,
            u=juan["user"]["id"],
        )
        assert suyos.scalar() == 0


class TestSoloSeAnotaASiMismo:
    async def test_who_claims_in_play_scores_only_himself(self, client: AsyncClient):
        """
        Given: la partida de Ana en juego con dos invitados y el hueco de Juan; anota Ana
        When: Juan ocupa su hueco
        Then: Ana sigue cubriendo a los dos invitados, Juan solo a sí mismo, y no puede
              anotar a un invitado (403) (S1)
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        partida, hueco, token = await _partida_con_hueco(client, ana)
        set_auth_cookies(client, ana["cookies"])
        invitados = []
        for nombre in ("Eva", "Luz"):
            r = await client.post(
                f"{PARTIDAS}/{partida}/participants/guest",
                json={"first_name": nombre, "last_name": "Gil"},
            )
            invitados.append(
                next(p for p in r.json()["participants"] if p["name"] == f"{nombre} Gil")[
                    "participant_id"
                ]
            )
        await _empieza(client, ana, partida)

        assert (await _ocupa(client, juan, token, hueco)).status_code == 200
        detalle = (await _detalle(client, ana, partida)).json()
        ajenos = []
        for invitado in invitados:
            set_auth_cookies(client, juan["cookies"])
            ajenos.append(
                await client.post(
                    f"{PARTIDAS}/{partida}/participants/{invitado}/holes/1/score",
                    json={"score": 5},
                )
            )

        reparto = {
            a["scorer_participant_id"]: sorted(a["covered_participant_ids"])
            for a in detalle["scoring_assignments"]
        }
        assert reparto == {
            ana["user"]["id"]: sorted([ana["user"]["id"], *invitados]),
            juan["user"]["id"]: [juan["user"]["id"]],
        }
        assert [r.status_code for r in ajenos] == [403, 403]
