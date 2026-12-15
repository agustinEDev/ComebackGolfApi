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
| P4   | Juan sin género                                      | 400 GENDER_REQUIRED, el enlace sin     |
|      |                                                      | gastar; Bea, ALREADY_USED              |
| P5   | Ana la anula                                         | Su enlace dice CLOSED                  |
| P6   | Sin ser el organizador / sin nombre / nombre que se  | 403 / 422 / 422                        |
|      | queda vacío al limpiarlo                             |                                        |
| P7   | Las listas: pendiente, atada (sin género) y aceptada | El organizador ve el nombre y luego la |
|      |                                                      | cuenta; Juan, en «Mis invitaciones»,   |
|      |                                                      | la atada y la aceptada                 |
| P8   | En espera al cerrar y reabierta                      | Cerrada, el enlace dice CLOSED;        |
|      |                                                      | reabierta, vuelve a servir             |
| P9   | Doble pulsación a la vez                             | Las dos 200; una entra, la otra        |
|      |                                                      | `already_in`                           |
| P10  | El enlace de una invitación por correo, o de una     | 404: solo las personales vigentes      |
|      | personal caducada                                    |                                        |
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
    async def test_the_organiser_invites_by_name_and_sees_it(self, client: AsyncClient):
        """P1"""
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

    async def test_its_preview_and_card_say_nothing_of_the_invitee(self, client: AsyncClient):
        """P2"""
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
    async def test_juan_enters_and_then_it_is_used(self, client: AsyncClient):
        """P3"""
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

    async def test_without_gender_the_link_stays_unspent_and_his(self, client: AsyncClient):
        """P4"""
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        juan = await _persona(client, "Juan", gender=None)
        _, invitacion, enlace = await _con_enlace(client, ana)

        r = await _entra(client, juan, enlace["token"])
        set_auth_cookies(client, bea["cookies"])
        vista_de_bea = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        de_bea = await _entra(client, bea, enlace["token"])

        assert (r.status_code, r.json()["error_code"]) == (400, "GENDER_REQUIRED")
        # Atada a Juan: a Bea, con sesión, ya está usada
        assert vista_de_bea["state"] == "USED"
        usado = await sql_en_la_bd_de_test(
            "select used_at from invite_links where id = :i", i=enlace["id"]
        )
        assert usado.scalar() is None
        estado = await _estado(invitacion["id"])
        assert (estado.status, str(estado.invitee_user_id)) == ("PENDING", juan["user"]["id"])
        assert (de_bea.status_code, de_bea.json().get("reason")) == (409, "ALREADY_USED"), (
            de_bea.text
        )

    async def test_a_cancelled_one_is_closed(self, client: AsyncClient):
        """P5"""
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        _, invitacion, enlace = await _con_enlace(client, ana)
        set_auth_cookies(client, ana["cookies"])
        anulada = await client.post(f"/api/v1/invitations/{invitacion['id']}/cancel")

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()
        r = await _entra(client, juan, enlace["token"])

        assert anulada.status_code in (200, 204), anulada.text
        assert vista["state"] == "CLOSED"
        assert (r.status_code, r.json()["reason"]) == (409, "CLOSED")

    async def test_someone_else_or_no_name_cannot_invite(self, client: AsyncClient):
        """P6"""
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
    async def test_the_lists_show_pending_bound_and_accepted(self, client: AsyncClient):
        """P7"""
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
            return [i for i in mias.json()["invitations"] if i["id"] == invitacion["id"]]

        pendiente = await del_organizador()
        antes = await de_juan()
        assert (await _entra(client, juan, enlace["token"])).status_code == 400
        atada = await del_organizador()
        suya = await de_juan()
        set_auth_cookies(client, juan["cookies"])
        await client.patch("/api/v1/users/profile", json={"gender": "MALE"})
        aceptada_ahora = await _entra(client, juan, enlace["token"])
        aceptada = await del_organizador()

        assert (pendiente["invitee_name"], pendiente["invitee_user_id"]) == ("Juan Pérez", None)
        assert antes == []
        assert atada["invitee_user_id"] == juan["user"]["id"]
        assert atada["invitee_name"] and atada["invitee_email"] is None
        assert [(i["status"], i["invitee_email"]) for i in suya] == [("PENDING", None)]
        assert aceptada_ahora.status_code == 200, aceptada_ahora.text
        assert (aceptada["status"], aceptada["invitee_user_id"]) == (
            "ACCEPTED",
            juan["user"]["id"],
        )

    async def test_on_hold_when_closing_and_back_when_reopening(self, client: AsyncClient):
        """P8"""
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

    async def test_a_simultaneous_double_tap_enters_once(self, client: AsyncClient):
        """P9"""
        import asyncio

        from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import _propio

        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        _, invitacion, enlace = await _con_enlace(client, ana)
        ruta = f"{ENLACES}/{enlace['token']}/join"

        una, otra = await asyncio.gather(_propio(juan, "POST", ruta), _propio(juan, "POST", ruta))

        assert (una.status_code, otra.status_code) == (200, 200), (una.text, otra.text)
        assert sorted([una.json()["already_in"], otra.json()["already_in"]]) == [False, True]
        assert (await _estado(invitacion["id"])).status == "ACCEPTED"

    async def test_only_open_personal_invitations_have_a_link(self, client: AsyncClient):
        """P10"""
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
