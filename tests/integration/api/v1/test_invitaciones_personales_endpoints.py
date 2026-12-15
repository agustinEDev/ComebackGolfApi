"""
Invitar por WhatsApp a un torneo, de punta a punta sobre PostgreSQL (ADR-067): una
invitación personal, solo con el nombre, que viaja como enlace personal.

| Caso | Situación                                            | Resultado                              |
|------|------------------------------------------------------|----------------------------------------|
| P1   | Ana invita a «Juan Pérez» por WhatsApp                | 201, pendiente, sin correo; en su lista|
|      |                                                      | sale con el nombre                     |
| P2   | Ana pide su enlace; se ve sin sesión                  | Personal; el torneo, quién invita y la |
|      |                                                      | fecha; nada del invitado               |
| P3   | Juan entra con él                                    | Inscrito y la invitación aceptada; a   |
|      |                                                      | Ana, su aviso; después, USED y Bea,    |
|      |                                                      | ALREADY_USED                           |
| P4   | Juan sin género                                      | 400 GENDER_REQUIRED sin atarla: el     |
|      |                                                      | enlace sin gastar y libre; Bea entra   |
| P5   | Ana la anula                                         | Su enlace queda anulado: REVOKED       |
| P6   | Sin ser el organizador / sin nombre / nombre que se  | 403 / 422 / 422                        |
|      | queda vacío al limpiarlo                             |                                        |
| P7   | Las listas: pendiente, tras fallar el perfil y       | El organizador ve el nombre (también   |
|      | aceptada                                             | tras el fallo: nadie la tiene) y luego |
|      |                                                      | la cuenta; Juan no la ve pendiente     |
| P8   | En espera al cerrar y reabierta                      | Cerrada, el enlace dice CLOSED;        |
|      |                                                      | reabierta, vuelve a servir             |
| P9   | Doble pulsación a la vez                             | Las dos 200; una entra, la otra        |
|      |                                                      | `already_in`                           |
| P10  | El enlace de una invitación por correo, o de una     | 404: solo las personales vigentes      |
|      | personal caducada                                    |                                        |
| P11  | Juan vuelve a abrir su enlace, ya dentro             | Vista previa OPEN; entrar, 200 y       |
|      |                                                      | `already_in`                           |
| P12  | Pedro, quitado por Ana después de invitar a «Juan»   | 409 CLOSED sin atarla; Juan entra      |
| P14  | La personal se quedó sin plaza (NO_ROOM)             | Su enlace dice FULL (y entrar, FULL)   |
| P13  | Bea, ya inscrita, abre y usa el enlace de Juan       | Vista previa y entrar, ALREADY_PLAYING |
|      |                                                      | (409); el enlace, sin gastar           |
"""

import uuid

import pytest
from httpx import AsyncClient

from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.settings import Settings
from tests.conftest import set_auth_cookies, sql_en_la_bd_de_test
from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import (
    _entra,
    _persona,
    _torneo,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

ENLACES = "/api/v1/invite-links"


@pytest.fixture(autouse=True)
def push_encendido(monkeypatch):
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))


async def _invita(client, ana, torneo, nombre="Juan Pérez"):
    set_auth_cookies(client, ana["cookies"])
    return await client.post(
        f"/api/v1/competitions/{torneo['id']}/invitations/personal",
        json={"invitee_name": nombre},
    )


async def _enlace(client, ana, torneo, invitacion) -> dict:
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(
        ENLACES,
        json={"target_kind": "COMPETITION", "target_id": torneo["id"], "personal_for": invitacion},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _con_enlace(client, ana):
    torneo = await _torneo(client, ana)
    invitacion = (await _invita(client, ana, torneo)).json()
    return torneo, invitacion, await _enlace(client, ana, torneo, invitacion["id"])


async def _estado(invitacion_id):
    fila = await sql_en_la_bd_de_test(
        "select status, invitee_user_id, invitee_email from invitations where id = :i",
        i=invitacion_id,
    )
    return fila.one()


class TestInvitarPorWhatsApp:
    async def test_invite_by_name_201_and_listed(self, client: AsyncClient):
        """
        P1. Given el torneo de Ana
        When: Ana invita a «Juan Pérez» por WhatsApp
        Then: 201, pendiente y sin correo; en su lista, con el nombre
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)

        r = await _invita(client, ana, torneo)
        set_auth_cookies(client, ana["cookies"])
        lista = await client.get(f"/api/v1/competitions/{torneo['id']}/invitations")

        assert r.status_code == 201, r.text
        assert (r.json()["status"], r.json()["invitee_email"]) == ("PENDING", None)
        assert r.json()["invitee_name"] == "Juan Pérez"
        assert lista.status_code == 200, lista.text
        assert "Juan Pérez" in [i["invitee_name"] for i in lista.json()["invitations"]]
        assert (await _estado(r.json()["id"])).invitee_email is None

    async def test_preview_personal_link_nothing_of_invitee(self, client: AsyncClient):
        """
        P2. Given el enlace de la invitación personal
        When: se ve sin sesión
        Then: personal, con el torneo, quién invita y la fecha; nada del invitado
        """
        ana = await _persona(client, "Ana")
        torneo, invitacion, enlace = await _con_enlace(client, ana)

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        tarjeta = (await client.get(f"{ENLACES}/{enlace['token']}/card")).text

        assert enlace["personal_for"] == invitacion["id"]
        assert (vista["state"], vista["personal"]) == ("OPEN", True)
        assert vista["target_name"] == "Copa de Invierno"
        assert vista["inviter_name"] == "Ana Enlace"
        assert vista["date"] == torneo["start_date"]
        assert "Juan" not in str(vista) and "Juan" not in tarjeta
        assert "Copa de Invierno" in tarjeta


class TestEntrarConElla:
    async def test_join_personal_enrolled_then_used(self, client: AsyncClient):
        """
        P3. Given el enlace de la invitación personal de «Juan Pérez»
        When: Juan entra, y luego Bea
        Then: Juan inscrito y la invitación aceptada, con aviso a Ana; después, USED y Bea, ALREADY_USED
        """
        ana, juan, bea = [await _persona(client, n) for n in ("Ana", "Juan", "Bea")]
        torneo, invitacion, enlace = await _con_enlace(client, ana)

        r = await _entra(client, juan, enlace["token"])
        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        de_bea = await _entra(client, bea, enlace["token"])

        assert r.status_code == 200, r.text
        assert r.json()["already_in"] is False
        estado = await _estado(invitacion["id"])
        assert (estado.status, str(estado.invitee_user_id)) == ("ACCEPTED", juan["user"]["id"])
        inscripcion = await sql_en_la_bd_de_test(
            "select status from enrollments where competition_id = :c and user_id = :u",
            c=torneo["id"],
            u=juan["user"]["id"],
        )
        assert inscripcion.scalar() == "APPROVED"
        aviso = await sql_en_la_bd_de_test(
            "select payload from activity_events where user_id = :u "
            "and type = 'INVITE_LINK_SLOT_CLAIMED'",
            u=ana["user"]["id"],
        )
        assert aviso.one().payload["slot_name"] == "Juan Pérez"
        assert vista["state"] == "USED"
        assert (de_bea.status_code, de_bea.json()["reason"]) == (409, "ALREADY_USED")

    async def test_join_without_gender_400_and_free(self, client: AsyncClient):
        """
        P4. Given la invitación personal de «Juan Pérez» y Juan, sin género
        When: Juan entra con su enlace, y luego Bea
        Then: a Juan, 400 GENDER_REQUIRED sin atarla ni gastar el enlace; Bea lo ve
              abierto y entra
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        juan = await _persona(client, "Juan", gender=None)
        _, invitacion, enlace = await _con_enlace(client, ana)

        r = await _entra(client, juan, enlace["token"])
        estado = await _estado(invitacion["id"])
        usado = await sql_en_la_bd_de_test(
            "select used_at from invite_links where id = :i", i=enlace["id"]
        )
        set_auth_cookies(client, bea["cookies"])
        vista_de_bea = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        de_bea = await _entra(client, bea, enlace["token"])

        assert (r.status_code, r.json()["error_code"]) == (400, "GENDER_REQUIRED")
        assert usado.scalar() is None
        assert (estado.status, estado.invitee_user_id) == ("PENDING", None)
        assert vista_de_bea["state"] == "OPEN"
        assert de_bea.status_code == 200, de_bea.text

    async def test_cancel_personal_invitation_link_revoked(self, client: AsyncClient):
        """
        P5. Given la invitación personal de «Juan Pérez», con su enlace
        When: Ana la retira
        Then: su enlace queda anulado: la vista previa y entrar dicen REVOKED
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        _, invitacion, enlace = await _con_enlace(client, ana)
        set_auth_cookies(client, ana["cookies"])
        anulada = await client.post(f"/api/v1/invitations/{invitacion['id']}/cancel")

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        r = await _entra(client, juan, enlace["token"])

        assert anulada.status_code in (200, 204), anulada.text
        assert vista["state"] == "REVOKED"
        assert (r.status_code, r.json()["reason"]) == (409, "REVOKED")

    async def test_invite_not_creator_or_no_name_refused(self, client: AsyncClient):
        """
        P6. Given el torneo de Ana
        When: invita otro, o sin nombre, o con uno que se queda vacío al limpiarlo
        Then: 403, 422 y 422
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)

        ajena = await _invita(client, bea, torneo)
        sin_nombre = await _invita(client, ana, torneo, nombre="")
        vacio = await _invita(client, ana, torneo, nombre="<b></b>  ")

        assert ajena.status_code == 403, ajena.text
        assert sin_nombre.status_code == 422, sin_nombre.text
        assert vacio.status_code == 422, vacio.text
        assert uuid.UUID(torneo["id"])


class TestLoQueVeCadaUno:
    async def test_list_invitations_after_profile_fails_and_accepted(self, client: AsyncClient):
        """
        P7. Given la invitación personal de «Juan Pérez» y Juan, sin género
        When: Juan entra (400), pone su género y entra otra vez
        Then: el organizador la ve con el nombre, sin cuenta, también tras el fallo, y luego
              aceptada por Juan; Juan nunca la ve pendiente en «Mis invitaciones»
        """
        ana = await _persona(client, "Ana")
        juan = await _persona(client, "Juan", gender=None)
        torneo, invitacion, enlace = await _con_enlace(client, ana)

        async def del_organizador():
            set_auth_cookies(client, ana["cookies"])
            lista = await client.get(f"/api/v1/competitions/{torneo['id']}/invitations")
            return next(i for i in lista.json()["invitations"] if i["id"] == invitacion["id"])

        async def de_juan():
            set_auth_cookies(client, juan["cookies"])
            mias = await client.get("/api/v1/invitations/me")
            return [i["status"] for i in mias.json()["invitations"] if i["id"] == invitacion["id"]]

        pendiente = await del_organizador()
        antes = await de_juan()
        assert (await _entra(client, juan, enlace["token"])).status_code == 400
        tras_el_fallo = await del_organizador()
        suya = await de_juan()
        set_auth_cookies(client, juan["cookies"])
        await client.patch("/api/v1/users/profile", json={"gender": "MALE"})
        aceptada_ahora = await _entra(client, juan, enlace["token"])
        aceptada = await del_organizador()

        assert (pendiente["invitee_name"], pendiente["invitee_user_id"]) == ("Juan Pérez", None)
        assert antes == []
        assert (tras_el_fallo["invitee_name"], tras_el_fallo["invitee_user_id"]) == (
            "Juan Pérez",
            None,
        )
        assert suya == []
        assert aceptada_ahora.status_code == 200, aceptada_ahora.text
        assert (aceptada["status"], aceptada["invitee_user_id"]) == (
            "ACCEPTED",
            juan["user"]["id"],
        )

    async def test_close_and_reopen_personal_on_hold_then_back(self, client: AsyncClient):
        """
        P8. Given la invitación personal de «Juan Pérez», con su enlace
        When: Ana cierra las inscripciones y luego las reabre
        Then: en espera, el enlace dice CLOSED; reabierta, vuelve a servir y Juan entra
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        torneo, invitacion, enlace = await _con_enlace(client, ana)
        set_auth_cookies(client, ana["cookies"])
        cerrar = await client.post(f"/api/v1/competitions/{torneo['id']}/close-enrollments")
        en_espera = (await _estado(invitacion["id"])).status
        client.cookies.clear()
        cerrada = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        set_auth_cookies(client, ana["cookies"])
        reabrir = await client.post(f"/api/v1/competitions/{torneo['id']}/reopen-enrollments")
        client.cookies.clear()
        reabierta = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        entra = await _entra(client, juan, enlace["token"])

        assert cerrar.status_code == 200, cerrar.text
        assert en_espera == "ON_HOLD"
        assert cerrada["state"] == "CLOSED"
        assert reabrir.status_code == 200, reabrir.text
        assert reabierta["state"] == "OPEN"
        assert entra.status_code == 200, entra.text

    async def test_join_double_tap_enters_once(self, client: AsyncClient):
        """
        P9. Given el enlace personal de Juan
        When: Juan entra dos veces a la vez
        Then: las dos 200: una entra, la otra `already_in`
        """
        import asyncio

        from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import _propio

        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        _, invitacion, enlace = await _con_enlace(client, ana)
        ruta = f"{ENLACES}/{enlace['token']}/join"

        una, otra = await asyncio.gather(_propio(juan, "POST", ruta), _propio(juan, "POST", ruta))

        assert (una.status_code, otra.status_code) == (200, 200), (una.text, otra.text)
        assert sorted([una.json()["already_in"], otra.json()["already_in"]]) == [False, True]
        assert (await _estado(invitacion["id"])).status == "ACCEPTED"

    async def test_get_link_email_or_expired_404(self, client: AsyncClient):
        """
        P10. Given una invitación por correo y una personal caducada
        When: Ana pide su enlace
        Then: 404: solo las personales vigentes tienen enlace
        """
        ana = await _persona(client, "Ana")
        torneo = await _torneo(client, ana)
        set_auth_cookies(client, ana["cookies"])
        por_correo = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations/by-email",
            json={"invitee_email": f"p10_{uuid.uuid4().hex[:6]}@test.com"},
        )
        caducada = (await _invita(client, ana, torneo)).json()
        await sql_en_la_bd_de_test(
            "update invitations set expires_at = timezone('utc', now()) - interval '1 minute' "
            "where id = :i",
            i=caducada["id"],
        )

        respuestas = []
        for invitacion_id in (por_correo.json()["id"], caducada["id"]):
            set_auth_cookies(client, ana["cookies"])
            respuestas.append(
                await client.post(
                    ENLACES,
                    json={
                        "target_kind": "COMPETITION",
                        "target_id": torneo["id"],
                        "personal_for": invitacion_id,
                    },
                )
            )

        assert por_correo.status_code == 201, por_correo.text
        assert [r.status_code for r in respuestas] == [404, 404]

    async def test_reopen_own_link_still_enrolled_already_in(self, client: AsyncClient):
        """
        P11. Given Juan, que entró con su enlace personal y sigue inscrito
        When: vuelve a abrirlo con su sesión y a entrar
        Then: la vista previa, OPEN («ya estás dentro»); entrar, 200 y `already_in`
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        _, _, enlace = await _con_enlace(client, ana)
        assert (await _entra(client, juan, enlace["token"])).status_code == 200

        set_auth_cookies(client, juan["cookies"])
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        otra_vez = await _entra(client, juan, enlace["token"])

        assert vista["state"] == "OPEN"
        assert otra_vez.status_code == 200, otra_vez.text
        assert otra_vez.json()["already_in"] is True

    async def test_join_removed_after_invitation_closed_and_free(self, client: AsyncClient):
        """
        P12. Given Pedro, inscrito y quitado por Ana después de invitar a «Juan Pérez»
        When: Pedro entra con el enlace personal de Juan, y luego Juan
        Then: a Pedro, 409 CLOSED sin atarla; Juan entra
        """
        ana, pedro, juan = [await _persona(client, n) for n in ("Ana", "Pedro", "Juan")]
        torneo, invitacion, enlace = await _con_enlace(client, ana)
        await sql_en_la_bd_de_test(
            "insert into enrollments (id, competition_id, user_id, status, created_at, "
            "updated_at, removed_by_organizer, removed_at) values (:e, :c, :u, 'WITHDRAWN', "
            "timezone('utc', now()), timezone('utc', now()), true, timezone('utc', now()))",
            e=str(uuid.uuid4()),
            c=torneo["id"],
            u=pedro["user"]["id"],
        )

        de_pedro = await _entra(client, pedro, enlace["token"])
        estado = await _estado(invitacion["id"])
        de_juan = await _entra(client, juan, enlace["token"])

        assert (de_pedro.status_code, de_pedro.json()["reason"]) == (409, "CLOSED")
        assert (estado.status, estado.invitee_user_id) == ("PENDING", None)
        assert de_juan.status_code == 200, de_juan.text

    async def test_join_already_enrolled_already_playing_as_preview(self, client: AsyncClient):
        """
        P13. Given Bea, ya inscrita en el torneo de Ana, y el enlace personal de «Juan Pérez»
        When: Bea lo abre con su sesión y entra
        Then: la vista previa y entrar dicen lo mismo, ALREADY_PLAYING (409), sin atarla ni
              gastar el enlace
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo, invitacion, enlace = await _con_enlace(client, ana)
        otra = (await _invita(client, ana, torneo, "Bea Gil")).json()
        suyo = await _enlace(client, ana, torneo, otra["id"])
        assert (await _entra(client, bea, suyo["token"])).status_code == 200

        set_auth_cookies(client, bea["cookies"])
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        r = await _entra(client, bea, enlace["token"])
        estado = await _estado(invitacion["id"])

        assert vista["state"] == "ALREADY_PLAYING"
        assert (r.status_code, r.json()["reason"]) == (409, "ALREADY_PLAYING")
        assert (estado.status, estado.invitee_user_id) == ("PENDING", None)

    async def test_preview_no_room_personal_full(self, client: AsyncClient):
        """
        P14. Given la invitación personal de «Juan Pérez», con su enlace, que se quedó sin
             plaza (NO_ROOM, como al llenarse el torneo)
        When: se abre su enlace y Juan entra
        Then: su enlace dice FULL, y entrar, FULL
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        _, invitacion, enlace = await _con_enlace(client, ana)
        await sql_en_la_bd_de_test(
            "update invitations set status = 'NO_ROOM' where id = :i", i=invitacion["id"]
        )

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        r = await _entra(client, juan, enlace["token"])

        assert vista["state"] == "FULL"
        assert (r.status_code, r.json()["reason"]) == (409, "FULL")
