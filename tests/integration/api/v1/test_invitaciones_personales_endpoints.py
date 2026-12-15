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
| P6   | Sin ser el organizador / sin nombre                  | 403 / 422                              |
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
        de_bea = await _entra(client, bea, enlace["token"])

        assert (r.status_code, r.json()["error_code"]) == (400, "GENDER_REQUIRED")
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

        assert ajena.status_code == 403, ajena.text
        assert sin_nombre.status_code == 422, sin_nombre.text
        assert uuid.UUID(torneo["id"])
