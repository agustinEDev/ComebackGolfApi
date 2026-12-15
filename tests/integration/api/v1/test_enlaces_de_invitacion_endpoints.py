"""
Los enlaces de invitación por WhatsApp, de punta a punta sobre PostgreSQL (ADR-066). En una
partida rápida, el enlace personal de cada hueco (ADR-067).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| E1   | El creador pide su enlace dos veces                    | 200, el mismo; dirección del sitio     |
| E2   | Otro lo pide                                           | 404 INVITE_LINK_NOT_FOUND              |
| E3   | Sacar otro                                             | El viejo REVOKED (409 al entrar)       |
| E4   | Anular                                                 | 204; entrar, 409 REVOKED               |
| P1   | Vista previa sin sesión                                | Nombre de pila, torneo, fecha, campo,  |
|      |                                                        | formato, plazas y estado               |
| P2   | Token manipulado o de un enlace que no existe          | El mismo 404                           |
| U1   | Entrar en un torneo abierto                            | APPROVED con el enlace; el organizador |
|      |                                                        | lo ve; Actividad y ALERT agrupada      |
| U2   | Entrar dos veces                                       | 200 `already_in`                       |
| U3   | Con una invitación pendiente                           | La invitación queda ACCEPTED           |
| U4   | Dos a la vez por la última plaza                       | Entra uno; el otro 409 FULL            |
| U5   | Inscripciones cerradas                                 | 409 CLOSED                             |
| U6   | Sin género                                             | 400 GENDER_REQUIRED                    |
| U7   | Partida rápida PENDING, sin ser amigos, por su hueco   | Participante; el creador lo ve         |
| U8   | Enlace de grupo de una partida / uno de antes vivo     | 422 GROUP_LINK_NOT_FOR_QUICK_MATCH /   |
|      |                                                        | 409 REVOKED                            |
| U9   | El creador con su enlace                               | 409 OWN_LINK                           |
| U10  | Bloqueado por el creador                               | 409 CLOSED                             |
| U11  | Correo sin verificar                                   | Entra igual                            |
| U13  | Sin sesión                                             | 401                                    |
| C1   | Tarjeta de un enlace bueno / malo                      | Open Graph sin script / la genérica    |
| B1   | El creador borra su cuenta                             | Sus enlaces, REVOKED y sin su nombre   |
"""

import asyncio
import uuid
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient

from main import app as fastapi_app
from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.settings import Settings
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.ayudas_de_la_cola import hexadecimal
from tests.conftest import (
    add_one_session,
    create_admin_user,
    create_authenticated_user,
    create_competition,
    inscrito_por_invitacion,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.test_quick_match_endpoints import _create_approved_golf_course

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "P@ssw0rd123!"
ENLACES = "/api/v1/invite-links"


@pytest.fixture(autouse=True)
def push_encendido(monkeypatch):
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))


async def _persona(client, nombre, **mas) -> dict:
    return await create_authenticated_user(
        client,
        f"enl_{nombre.lower()}_{uuid.uuid4().hex[:6]}@test.com",
        CLAVE,
        nombre,
        "Enlace",
        **mas,
    )


async def _torneo(client, creador, plazas=24) -> dict:
    inicio = ahora_utc_sin_zona().date() + timedelta(days=30)
    return await create_competition(
        client,
        creador["cookies"],
        {
            "name": "Copa de Invierno",
            "start_date": inicio.isoformat(),
            "end_date": (inicio + timedelta(days=1)).isoformat(),
            "main_country": "ES",
            "play_mode": "HANDICAP",
            "max_players": plazas,
            "team_assignment": "MANUAL",
            # Privado: el enlace deja entrar igual
            "visibility": "PRIVATE",
        },
    )


async def _enlace(client, creador, kind, target_id) -> dict:
    set_auth_cookies(client, creador["cookies"])
    r = await client.post(ENLACES, json={"target_kind": kind, "target_id": target_id})
    assert r.status_code == 200, r.text
    return r.json()


async def _entra(client, persona, token):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(f"{ENLACES}/{token}/join")


async def _inscripcion(competition_id, user_id):
    fila = await sql_en_la_bd_de_test(
        "select status, joined_via_link_id from enrollments "
        "where competition_id = :c and user_id = :u",
        c=competition_id,
        u=user_id,
    )
    return fila.first()


class TestElEnlaceDelCreador:
    async def test_creator_gets_same_link_twice_with_site_url(self, client: AsyncClient):
        """
        Given: un torneo de Ana
        When: Ana pide su enlace dos veces
        Then: el mismo, con la dirección /i/<token> del sitio principal
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)

        primero = await _enlace(client, ana, "COMPETITION", torneo["id"])
        segundo = await _enlace(client, ana, "COMPETITION", torneo["id"])

        assert primero["id"] == segundo["id"]
        assert primero["url"].endswith(f"/i/{primero['token']}")

    async def test_other_user_asking_link_gets_404(self, client: AsyncClient):
        """
        Given: el torneo de Ana
        When: Bea pide su enlace
        Then: 404 INVITE_LINK_NOT_FOUND
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)

        set_auth_cookies(client, bea["cookies"])
        r = await client.post(
            ENLACES, json={"target_kind": "COMPETITION", "target_id": torneo["id"]}
        )

        assert r.status_code == 404, r.text
        assert r.json()["error_code"] == "INVITE_LINK_NOT_FOUND"

    async def test_rotate_and_revoke_stop_old_link(self, client: AsyncClient):
        """
        Given: el enlace de Ana
        When: saca otro, y luego anula el nuevo
        Then: con el viejo y con el anulado, 409 REVOKED
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        viejo = await _enlace(client, ana, "COMPETITION", torneo["id"])

        set_auth_cookies(client, ana["cookies"])
        nuevo = (await client.post(f"{ENLACES}/{viejo['id']}/rotate")).json()
        anular = await client.post(f"{ENLACES}/{nuevo['id']}/revoke")

        assert nuevo["id"] != viejo["id"]
        assert anular.status_code == 204, anular.text
        for token in (viejo["token"], nuevo["token"]):
            r = await _entra(client, bea, token)
            assert r.status_code == 409, r.text
            assert r.json()["reason"] == "REVOKED"


class TestLaVistaPrevia:
    async def test_preview_without_session_shows_only_the_basics(self, client: AsyncClient):
        """
        Given: el enlace al torneo privado de Ana
        When: se ve sin sesión
        Then: «Ana», el torneo, su fecha, sus plazas y OPEN; nada de sus jugadores
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])

        client.cookies.clear()
        r = await client.get(f"{ENLACES}/{enlace['token']}")

        assert r.status_code == 200, r.text
        vista = r.json()
        assert vista["inviter_name"] == "Ana Enlace"
        assert vista["target_name"] == "Copa de Invierno"
        assert vista["date"] == torneo["start_date"]
        assert vista["state"] == "OPEN"
        assert vista["free_places"] == 23
        assert set(vista) == {
            "target_kind", "inviter_name", "target_name", "date",
            "course_name", "format", "free_places", "state", "token",
            # Si el organizador revisará la entrada (ADR-066): este enlace, no
            "requires_approval",
            # Si es personal y su barra (ADR-067): de grupo, sin barra
            "personal", "tee_color", "tee_gender", "tee_editable",
        }  # fmt: skip
        assert (vista["personal"], vista["tee_color"]) == (False, None)

    async def test_tampered_or_unknown_token_gives_same_404(self, client: AsyncClient):
        """
        Given: un token con el MAC cambiado y uno bien formado de otro servidor
        When: se ven
        Then: el mismo 404 en los dos
        """
        ana = await _persona(client, "Ana")
        enlace = await _enlace(client, ana, "COMPETITION", (await _torneo(client, ana))["id"])
        id_, mac = enlace["token"].split(".")
        cambiado = f"{id_}.{'A' if mac[0] != 'A' else 'B'}{mac[1:]}"

        client.cookies.clear()
        respuestas = [await client.get(f"{ENLACES}/{t}") for t in (cambiado, "AAAA.BBBB")]

        assert [r.status_code for r in respuestas] == [404, 404]
        assert respuestas[0].json() == respuestas[1].json()


class TestEntrarEnUnTorneo:
    async def test_join_open_tournament_enrolls_and_notifies_creator(self, client: AsyncClient):
        """
        Given: el torneo privado de Ana con sitio y Bea, que no es su amiga
        When: Bea entra con el enlace
        Then: APPROVED con el enlace; Ana lo ve en la lista; Actividad y una ALERT
              agrupada por el torneo, con Bea de actor
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        set_auth_cookies(client, ana["cookies"])
        await client.put(
            "/api/v1/users/me/push-token", json={"platform": "IOS", "token": hexadecimal("ana")}
        )
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])

        r = await _entra(client, bea, enlace["token"])

        assert r.status_code == 200, r.text
        assert r.json() == {
            "target_kind": "COMPETITION", "target_id": torneo["id"], "already_in": False,
            "pending_approval": False,
        }  # fmt: skip
        estado, via = await _inscripcion(torneo["id"], bea["user"]["id"])
        assert estado == "APPROVED"
        assert str(via) == enlace["id"]
        set_auth_cookies(client, ana["cookies"])
        lista = (await client.get(f"/api/v1/competitions/{torneo['id']}/enrollments")).json()
        marcas = {i["user_id"]: i["joined_via_link"] for i in lista}
        assert marcas[bea["user"]["id"]] is True
        assert marcas[ana["user"]["id"]] is False
        eventos = await sql_en_la_bd_de_test(
            "select count(*) from activity_events where user_id = :u and type = 'INVITE_LINK_JOINED'",
            u=ana["user"]["id"],
        )
        assert eventos.scalar() == 1
        alerta = (
            await sql_en_la_bd_de_test(
                "select group_key, actor_id from push_outbox "
                "where user_id = :u and reason = 'INVITE_LINK_JOINED'",
                u=ana["user"]["id"],
            )
        ).one()
        assert alerta.group_key == f"INVITE_LINK_JOINED:{torneo['id']}"
        assert str(alerta.actor_id) == bea["user"]["id"]

    async def test_join_twice_is_idempotent(self, client: AsyncClient):
        """
        Given: Bea ya entró con el enlace
        When: vuelve a entrar
        Then: 200 con `already_in` y un solo aviso para Ana
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _entra(client, bea, enlace["token"])

        r = await _entra(client, bea, enlace["token"])

        assert r.status_code == 200, r.text
        assert r.json()["already_in"] is True
        eventos = await sql_en_la_bd_de_test(
            "select count(*) from activity_events where user_id = :u and type = 'INVITE_LINK_JOINED'",
            u=ana["user"]["id"],
        )
        assert eventos.scalar() == 1

    async def test_join_with_pending_invitation_accepts_it(self, client: AsyncClient):
        """
        Given: Bea tiene una invitación pendiente de Ana a su torneo
        When: entra con el enlace
        Then: dentro, y la invitación queda ACCEPTED
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )
        assert r.status_code == 201, r.text
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])

        assert (await _entra(client, bea, enlace["token"])).status_code == 200

        set_auth_cookies(client, bea["cookies"])
        invitaciones = (await client.get("/api/v1/invitations/me")).json()["invitations"]
        assert [i["status"] for i in invitaciones] == ["ACCEPTED"]

    async def test_two_at_once_for_last_place_only_one_enters(
        self, client: AsyncClient, monkeypatch
    ):
        """
        Given: un torneo de 2 plazas con Ana (la creadora) dentro
        When: Bea entra y, con ella ya dentro de la transacción, Carla también
        Then: entra una sola; la otra, 409 FULL

        Sin esperas fijas (BE #156): Carla sale cuando Bea ya tiene la fila del torneo, y
        Bea no sigue hasta que Carla está esperando un candado en PostgreSQL o, sin el
        bloqueo de la fila, ha llegado también a mirar las plazas: así las dos leen a la
        vez si el bloqueo falta, y el test falla siempre.
        """
        from src.modules.competition.application.use_cases import (
            join_competition_by_invite_link_use_case as caso,
        )

        ana = await _persona(client, "Ana")
        bea, carla = await _persona(client, "Bea"), await _persona(client, "Carla")
        torneo = await _torneo(client, ana, plazas=2)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        client.cookies.clear()

        original = caso.exigir_sitio
        llegadas: list[int] = []
        bea_dentro = asyncio.Event()

        async def hacer_sitio_a_la_vez(uow, competition):
            llegadas.append(1)
            if len(llegadas) == 1:
                bea_dentro.set()
                await _hasta_que_alguien_espere_un_candado(
                    lambda: len(llegadas) > 1, "SELECT competitions.%"
                )
            return await original(uow, competition)

        monkeypatch.setattr(caso, "exigir_sitio", hacer_sitio_a_la_vez)

        async def entra(persona):
            cookies = persona["cookies"]
            async with AsyncClient(
                transport=ASGITransport(app=fastapi_app),
                base_url="http://test",
                headers={"X-Test-Client-ID": f"enl-{uuid.uuid4()}"},
                cookies=cookies,
            ) as propio:
                return await propio.post(
                    f"{ENLACES}/{enlace['token']}/join",
                    headers={"X-CSRF-Token": cookies.get("csrf_token", "")},
                )

        primera = asyncio.create_task(entra(bea))
        await bea_dentro.wait()
        respuestas = await asyncio.gather(primera, entra(carla))

        assert [r.status_code for r in respuestas] == [200, 409], [r.text for r in respuestas]
        assert respuestas[1].json()["reason"] == "FULL"
        aprobadas = await sql_en_la_bd_de_test(
            "select count(*) from enrollments where competition_id = :c and status = 'APPROVED'",
            c=torneo["id"],
        )
        assert aprobadas.scalar() == 2

    async def test_join_closed_tournament_gives_closed(self, client: AsyncClient):
        """
        Given: un torneo con las inscripciones cerradas
        When: Bea entra con el enlace
        Then: 409 CLOSED
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await sql_en_la_bd_de_test(
            "update competitions set status = 'CLOSED' where id = :c", c=torneo["id"]
        )

        r = await _entra(client, bea, enlace["token"])

        assert r.status_code == 409, r.text
        assert r.json()["error_code"] == "INVITE_LINK_NOT_AVAILABLE"
        assert r.json()["reason"] == "CLOSED"

    async def test_join_without_gender_gives_gender_required(self, client: AsyncClient):
        """
        Given: Bea sin género en su perfil
        When: entra con el enlace
        Then: 400 GENDER_REQUIRED y no entra
        """
        ana = await _persona(client, "Ana")
        bea = await _persona(client, "Bea", gender=None)
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])

        r = await _entra(client, bea, enlace["token"])

        assert r.status_code == 400, r.text
        assert r.json()["error_code"] == "GENDER_REQUIRED"
        assert await _inscripcion(torneo["id"], bea["user"]["id"]) is None

    async def test_creator_with_own_link_gives_own_link(self, client: AsyncClient):
        """
        Given: el enlace de Ana
        When: la propia Ana entra con él
        Then: 409 OWN_LINK
        """
        ana = await _persona(client, "Ana")
        enlace = await _enlace(client, ana, "COMPETITION", (await _torneo(client, ana))["id"])

        r = await _entra(client, ana, enlace["token"])

        assert r.status_code == 409, r.text
        assert r.json()["reason"] == "OWN_LINK"

    async def test_blocked_by_creator_gives_closed(self, client: AsyncClient):
        """
        Given: Ana ha bloqueado a Bea
        When: Bea entra con el enlace de Ana
        Then: 409 CLOSED (como uno cerrado: no delata el bloqueo) y no entra
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"/api/v1/friends/{bea['user']['id']}/block")).status_code in (
            200,
            201,
        )

        r = await _entra(client, bea, enlace["token"])

        assert r.status_code == 409, r.text
        assert r.json()["reason"] == "CLOSED"
        assert await _inscripcion(torneo["id"], bea["user"]["id"]) is None

    async def test_unverified_email_enters_anyway(self, client: AsyncClient):
        """
        Given: Bea sin el correo verificado
        When: entra con el enlace
        Then: entra: el enlace prueba la invitación
        """
        ana = await _persona(client, "Ana")
        bea = await _persona(client, "Bea", verificar=False)
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])

        r = await _entra(client, bea, enlace["token"])

        assert r.status_code == 200, r.text
        assert (await _inscripcion(torneo["id"], bea["user"]["id"]))[0] == "APPROVED"

    async def test_join_without_session_gives_401(self, client: AsyncClient):
        """
        Given: un enlace bueno
        When: alguien sin sesión intenta entrar
        Then: 401
        """
        ana = await _persona(client, "Ana")
        enlace = await _enlace(client, ana, "COMPETITION", (await _torneo(client, ana))["id"])

        client.cookies.clear()
        r = await client.post(f"{ENLACES}/{enlace['token']}/join")

        assert r.status_code == 401, r.text


class TestEntrarEnUnaPartidaRapida:
    async def _partida(self, client, ana) -> str:
        admin = await create_admin_user(
            client, f"enl_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Enlace"
        )
        campo = await _create_approved_golf_course(client, admin, ana)
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            "/api/v1/quick-matches", json={"golf_course_id": campo, "scoring_format": "STABLEFORD"}
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    async def test_join_pending_match_without_friendship(self, client: AsyncClient):
        """
        Given: la partida PENDING de Ana con el hueco de Bea, que no es su amiga
        When: Bea entra con su enlace personal
        Then: es participante y Ana la ve marcada como entrada por el enlace (U7)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        partida = await self._partida(client, ana)
        _, token = await hueco_con_enlace(client, ana, partida, "Bea")

        r = await _entra(client, bea, token)

        assert r.status_code == 200, r.text
        set_auth_cookies(client, ana["cookies"])
        detalle = (await client.get(f"/api/v1/quick-matches/{partida}")).json()
        marcas = {p["user_id"]: p["joined_via_link"] for p in detalle["participants"]}
        assert marcas == {ana["user"]["id"]: False, bea["user"]["id"]: True}

    async def test_quick_match_has_no_group_link(self, client: AsyncClient):
        """
        Given: la partida de Ana, y un enlace de grupo suyo de antes que quedó vivo
        When: Ana pide el de grupo y saca otro del de antes; Bea entra con él y lo ve
        Then: 422 GROUP_LINK_NOT_FOR_QUICK_MATCH las dos veces; 409 REVOKED; REVOKED (U8)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        partida = await self._partida(client, ana)
        viejo, token = await enlace_de_grupo_de_antes(ana, partida)

        set_auth_cookies(client, ana["cookies"])
        pedir = await client.post(
            ENLACES, json={"target_kind": "QUICK_MATCH", "target_id": partida}
        )
        set_auth_cookies(client, ana["cookies"])
        otro = await client.post(f"{ENLACES}/{viejo}/rotate")
        entrar = await _entra(client, bea, token)
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{token}")).json()

        assert [r.status_code for r in (pedir, otro)] == [422, 422], (pedir.text, otro.text)
        assert {r.json()["error_code"] for r in (pedir, otro)} == {"GROUP_LINK_NOT_FOR_QUICK_MATCH"}
        assert (entrar.status_code, entrar.json()["reason"]) == (409, "REVOKED")
        assert vista["state"] == "REVOKED"


async def hueco_con_enlace(client, ana, partida, nombre, **mas) -> tuple[str, str]:
    """El hueco «nombre» de la partida de Ana (barra amarilla) y su enlace personal."""
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(
        f"/api/v1/quick-matches/{partida}/participants/guest",
        json={
            "first_name": nombre,
            "handicap": 12.0,
            "tee_color": "YELLOW",
            "tee_gender": "MALE",
            "reserved_for_link": True,
            **mas,
        },
    )
    assert r.status_code == 201, r.text
    hueco = next(p for p in r.json()["participants"] if p["name"] == nombre)["participant_id"]
    set_auth_cookies(client, ana["cookies"])
    enlace = await client.post(
        ENLACES, json={"target_kind": "QUICK_MATCH", "target_id": partida, "personal_for": hueco}
    )
    assert enlace.status_code == 200, enlace.text
    return hueco, enlace.json()["token"]


async def enlace_de_grupo_de_antes(creador, partida) -> tuple[str, str]:
    """Un enlace de grupo de una partida rápida vivo, como los de antes de ADR-067."""
    from src.config.settings import settings
    from src.modules.invite_link.domain.value_objects.invite_link_id import InviteLinkId
    from src.modules.invite_link.infrastructure.security.hmac_invite_link_signer import (
        HmacInviteLinkSigner,
    )

    viejo = str(uuid.uuid4())
    await sql_en_la_bd_de_test(
        "insert into invite_links (id, target_kind, target_id, created_by, created_at) "
        "values (:id, 'QUICK_MATCH', :m, :u, timezone('utc', now()))",
        id=viejo,
        m=partida,
        u=creador["user"]["id"],
    )
    return viejo, HmacInviteLinkSigner(settings.SECRET_KEY).sign(InviteLinkId(viejo))


class TestLaTarjetaDeWhatsApp:
    async def test_card_of_good_link_has_open_graph_and_no_script(self, client: AsyncClient):
        """
        Given: el enlace de Ana a su torneo
        When: un rastreador pide la tarjeta
        Then: 200 HTML con «Ana te invita a Copa de Invierno», sin script, CSP estricta
              y sin caché
        """
        ana = await _persona(client, "Ana")
        enlace = await _enlace(client, ana, "COMPETITION", (await _torneo(client, ana))["id"])

        client.cookies.clear()
        r = await client.get(f"{ENLACES}/{enlace['token']}/card")

        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/html")
        assert 'content="Ana Enlace te invita a Copa de Invierno"' in r.text
        assert f'content="{enlace["url"]}"' in r.text
        assert "<script" not in r.text.lower()
        assert "default-src 'none'" in r.headers["content-security-policy"]
        assert "no-store" in r.headers["cache-control"]

    async def test_card_of_bad_token_is_generic(self, client: AsyncClient):
        """
        Given: un token que no vale
        When: se pide la tarjeta
        Then: 200 con la tarjeta genérica de Comeback Golf
        """
        client.cookies.clear()
        r = await client.get(f"{ENLACES}/AAAA.BBBB/card")

        assert r.status_code == 200, r.text
        assert '<meta property="og:title" content="Comeback Golf">' in r.text
        assert "invita" not in r.text.lower()


class TestCuentaBorrada:
    async def test_deleting_creator_account_revokes_links_and_hides_name(self, client: AsyncClient):
        """
        Given: el enlace de Ana a su torneo, ya terminado (si no, no la deja borrarse)
        When: Ana borra su cuenta
        Then: el enlace queda anulado: entrar da 409 REVOKED y la vista previa dice
              REVOKED sin el nombre de Ana
        """
        from src.config.dependencies import get_buzon_de_la_app

        class _Buzon:
            async def send(self, subject, text, reply_to):
                return True

        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await sql_en_la_bd_de_test(
            "update competitions set status = 'COMPLETED' where id = :c", c=torneo["id"]
        )
        fastapi_app.dependency_overrides[get_buzon_de_la_app] = _Buzon
        try:
            set_auth_cookies(client, ana["cookies"])
            borrar = await client.post(
                "/api/v1/users/me/delete",
                json={"password": CLAVE},
                headers={"X-CSRF-Token": client.cookies.get("csrf_token", "")},
            )
        finally:
            fastapi_app.dependency_overrides.pop(get_buzon_de_la_app, None)

        assert borrar.status_code == 200, borrar.text
        entrar = await _entra(client, bea, enlace["token"])
        assert entrar.status_code == 409 and entrar.json()["reason"] == "REVOKED", entrar.text
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        assert vista["state"] == "REVOKED"
        assert vista["inviter_name"] is None


class TestPartidaPorParejas:
    async def test_fourball_slot_keeps_its_team_and_starts(self, client: AsyncClient):
        """
        Given: el Fourball de Ana con 3 dentro y el hueco de Dora en el equipo B (un hueco
               lleva equipo, como cualquier invitado de una por parejas)
        When: Dora lo ocupa con su enlace y Ana empieza
        Then: Dora juega en el B, sin equipo pendiente, y la partida empieza
        """
        ana = await _persona(client, "Ana")
        admin = await create_admin_user(
            client, f"enl_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Enlace"
        )
        campo = await _create_approved_golf_course(client, admin, ana)
        set_auth_cookies(client, ana["cookies"])
        partida = (
            await client.post(
                "/api/v1/quick-matches", json={"golf_course_id": campo, "match_format": "FOURBALL"}
            )
        ).json()["id"]
        for sitio in ("A", "B"):
            otro = await create_authenticated_user(
                client,
                f"enl_g_{uuid.uuid4().hex[:6]}@test.com",
                CLAVE,
                "Invitado",
                f"Equipo{sitio}",
            )
            from tests.integration.api.v1.helpers.feed_helper import hacerse_amigos

            await hacerse_amigos(client, ana, otro)
            set_auth_cookies(client, ana["cookies"])
            r = await client.post(
                f"/api/v1/quick-matches/{partida}/participants",
                json={"friend_user_id": otro["user"]["id"], "team": sitio},
            )
            assert r.status_code == 201, r.text
        _, token = await hueco_con_enlace(client, ana, partida, "Dora", team="B")
        dora = await _persona(client, "Dora")
        assert (await _entra(client, dora, token)).status_code == 200

        set_auth_cookies(client, ana["cookies"])
        detalle = (await client.get(f"/api/v1/quick-matches/{partida}")).json()
        suya = next(p for p in detalle["participants"] if p["user_id"] == dora["user"]["id"])
        empezar = await client.post(
            f"/api/v1/quick-matches/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]}
        )

        assert suya["team"] == "B" and suya["team_pending"] is False
        assert empezar.status_code == 200, empezar.text


async def _hasta_que_alguien_espere_un_candado(o_si, patron: str, tope=500) -> bool:
    """
    Sin esperas fijas (BE #156): True en cuanto PostgreSQL tiene a alguien esperando un
    candado en una sentencia como `patron` (un ILIKE sobre su principio: PostgreSQL corta
    las largas, y el `FOR UPDATE` del final puede no verse; un SELECT que espera un candado
    es el de la fila bloqueada); False si antes `o_si()` dice que el otro ya ha pasado sin
    esperar. Mirar la sentencia, y no cualquier espera, evita que
    otra espera de la app (la de una cuenta, un aviso) se tome por la que se prueba.
    """
    for _ in range(tope):
        fila = await sql_en_la_bd_de_test(
            "select count(*) from pg_stat_activity "
            "where datname = current_database() and wait_event_type = 'Lock' "
            "and query ilike :patron",
            patron=patron,
        )
        if fila.scalar() > 0:
            return True

        if o_si():
            return False
        await asyncio.sleep(0.02)
    raise AssertionError("nadie llegó a esperar el candado")


async def _propio(persona, metodo, ruta, **kwargs):
    """Una petición con su propio cliente: para lanzar dos a la vez."""
    cookies = persona["cookies"]
    async with AsyncClient(
        transport=ASGITransport(app=fastapi_app),
        base_url="http://test",
        headers={"X-Test-Client-ID": f"enl-{uuid.uuid4()}"},
        cookies=cookies,
    ) as propio:
        return await propio.request(
            metodo, ruta, headers={"X-CSRF-Token": cookies.get("csrf_token", "")}, **kwargs
        )


class TestQuitadoNoVuelve:
    async def test_removed_by_organizer_cannot_come_back_but_self_withdrawn_can(
        self, client: AsyncClient
    ):
        """
        Given: Bea y Carla entraron con el enlace; Ana quita a Bea y Carla se retira sola
        When: las dos vuelven con el enlace
        Then: Bea, 409 CLOSED; Carla, dentro otra vez. Si Ana invita a Bea, Bea vuelve
        """
        ana = await _persona(client, "Ana")
        bea, carla = await _persona(client, "Bea"), await _persona(client, "Carla")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        for persona in (bea, carla):
            assert (await _entra(client, persona, enlace["token"])).status_code == 200
        de = {}
        for persona in (bea, carla):
            fila = await sql_en_la_bd_de_test(
                "select id from enrollments where competition_id = :c and user_id = :u",
                c=torneo["id"],
                u=persona["user"]["id"],
            )
            de[persona["user"]["id"]] = str(fila.scalar())
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(f"/api/v1/enrollments/{de[bea['user']['id']]}/remove")
        set_auth_cookies(client, carla["cookies"])
        irse = await client.post(f"/api/v1/enrollments/{de[carla['user']['id']]}/withdraw")
        assert (quitar.status_code, irse.status_code) == (200, 200), (quitar.text, irse.text)

        bea_vuelve = await _entra(client, bea, enlace["token"])
        carla_vuelve = await _entra(client, carla, enlace["token"])
        await inscrito_por_invitacion(client, ana["cookies"], torneo["id"], bea)

        assert bea_vuelve.status_code == 409 and bea_vuelve.json()["reason"] == "CLOSED"
        assert carla_vuelve.status_code == 200, carla_vuelve.text
        assert (await _inscripcion(torneo["id"], bea["user"]["id"]))[0] == "APPROVED"
        # La invitación aceptada la readmite: la marca del organizador se va
        marca = await sql_en_la_bd_de_test(
            "select removed_by_organizer from enrollments "
            "where competition_id = :c and user_id = :u",
            c=torneo["id"],
            u=bea["user"]["id"],
        )
        assert marca.scalar() is False

    async def test_kicked_from_quick_match_cannot_come_back_but_who_left_can(
        self, client: AsyncClient
    ):
        """
        Given: Bea y Carla entraron en sus huecos con su enlace; Ana quita a Bea y Carla se va
        When: vuelven con el mismo enlace, y con otro que les saca Ana
        Then: con el mismo, 409 ALREADY_USED (un solo uso); con otro, Bea 409 CLOSED y
              Carla dentro otra vez
        """
        ana = await _persona(client, "Ana")
        bea, carla = await _persona(client, "Bea"), await _persona(client, "Carla")
        partida = await TestEntrarEnUnaPartidaRapida()._partida(client, ana)
        huecos = {}
        for persona in (bea, carla):
            nombre = persona["user"]["first_name"]
            huecos[nombre] = await hueco_con_enlace(client, ana, partida, nombre)
            assert (await _entra(client, persona, huecos[nombre][1])).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.delete(
            f"/api/v1/quick-matches/{partida}/participants/{bea['user']['id']}"
        )
        set_auth_cookies(client, carla["cookies"])
        irse = await client.delete(
            f"/api/v1/quick-matches/{partida}/participants/{carla['user']['id']}"
        )
        assert (quitar.status_code, irse.status_code) == (200, 200), (quitar.text, irse.text)

        mismo = await _entra(client, bea, huecos["Bea"][1])
        nuevos = {}
        for nombre, (hueco, _) in huecos.items():
            set_auth_cookies(client, ana["cookies"])
            enlace = await client.post(
                ENLACES,
                json={"target_kind": "QUICK_MATCH", "target_id": partida, "personal_for": hueco},
            )
            set_auth_cookies(client, ana["cookies"])
            otro = await client.post(f"{ENLACES}/{enlace.json()['id']}/rotate")
            nuevos[nombre] = otro.json()["token"]
        bea_vuelve = await _entra(client, bea, nuevos["Bea"])
        carla_vuelve = await _entra(client, carla, nuevos["Carla"])

        assert (mismo.status_code, mismo.json()["reason"]) == (409, "ALREADY_USED")
        assert bea_vuelve.status_code == 409 and bea_vuelve.json()["reason"] == "CLOSED"
        assert carla_vuelve.status_code == 200, carla_vuelve.text


class TestTorneoConEquipos:
    async def test_teams_formed_closes_link_and_preview(self, client: AsyncClient):
        """
        Given: una Ryder con los equipos formados y las inscripciones reabiertas
        When: Eva entra con el enlace, y se ve la vista previa
        Then: 409 CLOSED y `state: CLOSED`; los equipos siguen formados
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        jugadores = [await _persona(client, n) for n in ("Bea", "Carla", "Dora")]
        for jugador in jugadores:
            await inscrito_por_invitacion(client, ana["cookies"], torneo["id"], jugador)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        set_auth_cookies(client, ana["cookies"])
        capitanes = await client.put(
            f"/api/v1/competitions/{torneo['id']}/captains",
            json={
                "team_a_captain_id": ana["user"]["id"],
                "team_b_captain_id": jugadores[0]["user"]["id"],
            },
        )
        equipos = await client.post(
            f"/api/v1/competitions/{torneo['id']}/teams",
            json={"competition_id": torneo["id"], "mode": "AUTOMATIC"},
        )
        reabrir = await client.post(f"/api/v1/competitions/{torneo['id']}/reopen-enrollments")
        assert [r.status_code for r in (capitanes, equipos, reabrir)] == [200, 201, 200], [
            r.text for r in (capitanes, equipos, reabrir)
        ]

        entrar = await _entra(client, await _persona(client, "Eva"), enlace["token"])
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()

        assert entrar.status_code == 409 and entrar.json()["reason"] == "CLOSED", entrar.text
        assert vista["state"] == "CLOSED"
        quedan = await sql_en_la_bd_de_test(
            "select count(*) from team_assignments where competition_id = :c", c=torneo["id"]
        )
        assert quedan.scalar() == 1


class TestNombreYCuenta:
    async def test_preview_and_card_use_alias(self, client: AsyncClient):
        """
        Given: Ana con el alias «Anita»
        When: se ven la vista previa y la tarjeta de su enlace
        Then: las dos dicen «Anita», como el aviso
        """
        ana = await _persona(client, "Ana")
        await sql_en_la_bd_de_test(
            "update users set alias = 'Anita' where id = :u", u=ana["user"]["id"]
        )
        enlace = await _enlace(client, ana, "COMPETITION", (await _torneo(client, ana))["id"])

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        tarjeta = await client.get(f"{ENLACES}/{enlace['token']}/card")

        assert vista["inviter_name"] == "Anita"
        assert 'content="Anita te invita a Copa de Invierno"' in tarjeta.text

    async def test_deactivated_creator_link_is_closed_without_name(self, client: AsyncClient):
        """
        Given: Ana con la cuenta desactivada
        When: se ve su enlace y Bea intenta entrar
        Then: `state: CLOSED` sin nombre, y 409 CLOSED
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        enlace = await _enlace(client, ana, "COMPETITION", (await _torneo(client, ana))["id"])
        await sql_en_la_bd_de_test(
            "update users set is_active = false where id = :u", u=ana["user"]["id"]
        )

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        entrar = await _entra(client, bea, enlace["token"])

        assert (vista["state"], vista["inviter_name"]) == ("CLOSED", None)
        assert entrar.status_code == 409 and entrar.json()["reason"] == "CLOSED", entrar.text


class TestFranjasYHandicap:
    async def _organizador(self, client) -> dict:
        ana = await _persona(client, "Ana")
        set_auth_cookies(client, ana["cookies"])
        r = await client.post(
            "/api/v1/handicaps/update", json={"user_id": ana["user"]["id"], "manual_handicap": 15.0}
        )
        assert r.status_code == 200, r.text
        return ana

    async def _stableford(self, client, ana) -> dict:
        inicio = ahora_utc_sin_zona().date() + timedelta(days=30)
        return await create_competition(
            client,
            ana["cookies"],
            {
                "name": "Medal de Invierno",
                "start_date": inicio.isoformat(),
                "end_date": inicio.isoformat(),
                "main_country": "ES",
                "play_mode": "HANDICAP",
                "tournament_type": "STABLEFORD",
                "stroke_play": {"category_limits": [12.0]},
                "visibility": "PRIVATE",
            },
        )

    async def test_tournament_with_tee_windows_enters_without_window(self, client: AsyncClient):
        """
        Given: un Stableford con una franja montada
        When: se ve el enlace y Bea (con hándicap) entra
        Then: `free_places` null (el cupo es de las franjas) y entra sin franja
        """
        ana = await self._organizador(client)
        torneo = await self._stableford(client, ana)
        await add_one_session(client, ana["cookies"], torneo)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        bea = await _persona(client, "Bea")
        await sql_en_la_bd_de_test(
            "update users set handicap = 18.0 where id = :u", u=bea["user"]["id"]
        )

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        entrar = await _entra(client, bea, enlace["token"])

        assert vista["free_places"] is None and vista["state"] == "OPEN"
        assert entrar.status_code == 200, entrar.text
        plazas = await sql_en_la_bd_de_test(
            "select count(*) from tee_window_places where user_id = :u", u=bea["user"]["id"]
        )
        assert plazas.scalar() == 0

    async def test_stableford_without_handicap_gives_handicap_required(self, client: AsyncClient):
        """
        Given: un Stableford y Bea sin hándicap
        When: entra con el enlace
        Then: 400 HANDICAP_REQUIRED
        """
        ana = await self._organizador(client)
        torneo = await self._stableford(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])

        r = await _entra(client, await _persona(client, "Bea"), enlace["token"])

        assert r.status_code == 400, r.text
        assert r.json()["error_code"] == "HANDICAP_REQUIRED"


class TestCarreras:
    async def test_revoke_while_joining_waits_for_the_join(self, client: AsyncClient, monkeypatch):
        """
        Given: Bea entrando con el enlace (ya dentro de su transacción)
        When: Ana lo anula a la vez
        Then: la anulación espera a que Bea termine (fila del enlace bloqueada): Bea entra,
              y después el enlace queda anulado; nunca entra nadie con uno ya anulado
        """
        from src.modules.competition.application.use_cases import (
            join_competition_by_invite_link_use_case as caso,
        )

        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        client.cookies.clear()
        original = caso.exigir_sitio
        bea_dentro, anulado, espero = asyncio.Event(), [], []

        async def hacer_sitio_esperando(uow, competition):
            bea_dentro.set()
            espero.append(
                await _hasta_que_alguien_espere_un_candado(
                    lambda: bool(anulado), "SELECT invite_links.%"
                )
            )
            return await original(uow, competition)

        monkeypatch.setattr(caso, "exigir_sitio", hacer_sitio_esperando)

        async def anula():
            r = await _propio(ana, "POST", f"{ENLACES}/{enlace['id']}/revoke")
            anulado.append(r)
            return r

        entrada = asyncio.create_task(_propio(bea, "POST", f"{ENLACES}/{enlace['token']}/join"))
        await bea_dentro.wait()
        entra, anula_r = await asyncio.gather(entrada, anula())

        # La anulación esperó a la entrada: no terminó mientras Bea seguía entrando
        assert espero == [True]
        assert entra.status_code == 200, entra.text
        assert anula_r.status_code == 204, anula_r.text
        assert (await _entra(client, await _persona(client, "Carla"), enlace["token"])).json()[
            "reason"
        ] == "REVOKED"

    async def test_two_rotations_at_once_leave_one_live_link(self, client: AsyncClient):
        """
        Given: el enlace de Ana
        When: saca otro dos veces a la vez
        Then: las dos responden 200 y queda un solo enlace vivo
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        client.cookies.clear()

        respuestas = await asyncio.gather(
            *(_propio(ana, "POST", f"{ENLACES}/{enlace['id']}/rotate") for _ in range(2))
        )

        assert [r.status_code for r in respuestas] == [200, 200], [r.text for r in respuestas]
        vivos = await sql_en_la_bd_de_test(
            "select count(*) from invite_links where target_id = :t and revoked_at is null",
            t=torneo["id"],
        )
        assert vivos.scalar() == 1


class TestPartidaRapidaOtrosNo:
    async def test_own_link_and_block_in_quick_match(self, client: AsyncClient):
        """
        Given: la partida de Ana con el hueco de Bea; Bea bloqueó a Ana
        When: Ana entra con el enlace del hueco y Bea con el suyo
        Then: Ana, 409 OWN_LINK; Bea, 409 CLOSED
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        partida = await TestEntrarEnUnaPartidaRapida()._partida(client, ana)
        _, token = await hueco_con_enlace(client, ana, partida, "Bea")
        enlace = {"token": token}
        set_auth_cookies(client, bea["cookies"])
        assert (await client.post(f"/api/v1/friends/{ana['user']['id']}/block")).status_code in (
            200,
            201,
        )

        propio = await _entra(client, ana, enlace["token"])
        bloqueada = await _entra(client, bea, enlace["token"])

        assert propio.status_code == 409 and propio.json()["reason"] == "OWN_LINK"
        assert bloqueada.status_code == 409 and bloqueada.json()["reason"] == "CLOSED"


class TestSolicitudDeUnRechazado:
    async def test_rejected_who_requests_again_is_closed_until_organizer_approves(
        self, client: AsyncClient
    ):
        """
        Given: el organizador rechazó a Bea, y Bea ha vuelto a pedir plaza (su solicitud
               conserva la marca: no la readmite nadie)
        When: Bea entra con el enlace, y después Ana aprueba su solicitud
        Then: el enlace, 409 CLOSED; al aprobarla Ana, APPROVED y sin la marca
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        # Una solicitud de antes de la inscripción directa, rechazada y pedida otra vez
        fila = await sql_en_la_bd_de_test(
            "insert into enrollments (id, competition_id, user_id, status, use_real_name, "
            "entered_waiting, removed_by_organizer, created_at, updated_at) values "
            "(:id, :c, :u, 'REQUESTED', true, false, true, now(), now()) returning id",
            id=str(uuid.uuid4()),
            c=torneo["id"],
            u=bea["user"]["id"],
        )
        solicitud = str(fila.scalar())

        entrar = await _entra(client, bea, enlace["token"])
        set_auth_cookies(client, ana["cookies"])
        aprobar = await client.post(f"/api/v1/enrollments/{solicitud}/approve")

        assert entrar.status_code == 409 and entrar.json()["reason"] == "CLOSED", entrar.text
        assert aprobar.status_code == 200, aprobar.text
        marca = await sql_en_la_bd_de_test(
            "select status, removed_by_organizer from enrollments where id = :id", id=solicitud
        )
        assert tuple(marca.one()) == ("APPROVED", False)


class TestRevisionDeSeguridad:
    async def test_revoked_link_preview_is_minimal_and_card_generic(self, client: AsyncClient):
        """
        Given: un enlace anulado
        When: se ven su vista previa y su tarjeta
        Then: la vista solo dice el tipo y REVOKED; la tarjeta, la genérica (M1)
        """
        ana = await _persona(client, "Ana")
        enlace = await _enlace(client, ana, "COMPETITION", (await _torneo(client, ana))["id"])
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"{ENLACES}/{enlace['id']}/revoke")).status_code == 204

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        tarjeta = await client.get(f"{ENLACES}/{enlace['token']}/card")

        assert vista["state"] == "REVOKED" and vista["target_kind"] == "COMPETITION"
        assert all(
            vista[k] is None
            for k in ("inviter_name", "target_name", "date", "course_name", "format")
        )
        assert '<meta property="og:title" content="Comeback Golf">' in tarjeta.text
        assert "invita" not in tarjeta.text.lower()
        assert "Copa de Invierno" not in tarjeta.text

    async def test_quick_match_block_with_any_player_closes(self, client: AsyncClient):
        """
        Given: la partida de Ana con Bea dentro; Carla bloqueó a Bea (no a Ana)
        When: Carla entra con el enlace de su hueco
        Then: 409 CLOSED (B1)
        """
        ana, bea, carla = [await _persona(client, n) for n in ("Ana", "Bea", "Carla")]
        partida = await TestEntrarEnUnaPartidaRapida()._partida(client, ana)
        _, de_bea = await hueco_con_enlace(client, ana, partida, "Bea")
        _, de_carla = await hueco_con_enlace(client, ana, partida, "Carla")
        enlace = {"token": de_carla}
        assert (await _entra(client, bea, de_bea)).status_code == 200
        set_auth_cookies(client, carla["cookies"])
        assert (await client.post(f"/api/v1/friends/{bea['user']['id']}/block")).status_code in (
            200,
            201,
        )

        r = await _entra(client, carla, enlace["token"])

        assert r.status_code == 409 and r.json()["reason"] == "CLOSED", r.text

    async def test_withdrawn_email_invitation_closes_until_invited_again(self, client: AsyncClient):
        """
        Given: Ana invitó a Bea por su correo (verificado) y luego retiró la invitación
        When: Bea entra con el enlace; Ana la vuelve a invitar y Bea entra otra vez
        Then: primero 409 CLOSED (B2); con la invitación nueva, dentro
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        set_auth_cookies(client, ana["cookies"])
        correo = await sql_en_la_bd_de_test(
            "select email from users where id = :u", u=bea["user"]["id"]
        )
        primera = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations/by-email",
            json={"invitee_email": correo.scalar()},
        )
        assert primera.status_code == 201, primera.text
        retirar = await client.post(f"/api/v1/invitations/{primera.json()['id']}/cancel")
        assert retirar.status_code == 204, retirar.text

        cerrado = await _entra(client, bea, enlace["token"])
        set_auth_cookies(client, ana["cookies"])
        otra = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )
        assert otra.status_code == 201, otra.text
        dentro = await _entra(client, bea, enlace["token"])

        assert cerrado.status_code == 409 and cerrado.json()["reason"] == "CLOSED", cerrado.text
        assert dentro.status_code == 200, dentro.text


class TestPresupuestoDeEnlacesNuevos:
    async def test_create_and_rotate_share_daily_budget_and_revoke_still_works(
        self, client: AsyncClient
    ):
        """
        Given: Ana con su enlace vivo y 99 enlaces más creados hoy (100 en 24 h)
        When: pide el que tiene, crea el de otro torneo, saca otro y anula
        Then: el vivo, el mismo (200); crear y sacar otro, 429 INVITE_LINK_LIMIT_REACHED
              (y el de antes sigue vivo); anular, 204
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        inicio = ahora_utc_sin_zona().date() + timedelta(days=40)
        otro = await create_competition(
            client,
            ana["cookies"],
            {
                "name": "Copa de Primavera",
                "start_date": inicio.isoformat(),
                "end_date": inicio.isoformat(),
                "main_country": "ES",
                "play_mode": "HANDICAP",
            },
        )
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        for _ in range(99):
            await sql_en_la_bd_de_test(
                "insert into invite_links (id, target_kind, target_id, created_by, created_at, "
                "revoked_at) values (:id, 'COMPETITION', :t, :u, now() - interval '1 hour', "
                "now())",
                id=str(uuid.uuid4()),
                t=str(uuid.uuid4()),
                u=ana["user"]["id"],
            )

        assert (await _enlace(client, ana, "COMPETITION", torneo["id"]))["id"] == enlace["id"]
        creado = await client.post(
            ENLACES, json={"target_kind": "COMPETITION", "target_id": otro["id"]}
        )
        rotado = await client.post(f"{ENLACES}/{enlace['id']}/rotate")

        for r in (creado, rotado):
            assert r.status_code == 429, r.text
            assert r.json()["error_code"] == "INVITE_LINK_LIMIT_REACHED"
        assert (await client.get(f"{ENLACES}/{enlace['token']}")).json()["state"] == "OPEN"
        assert (await client.post(f"{ENLACES}/{enlace['id']}/revoke")).status_code == 204
