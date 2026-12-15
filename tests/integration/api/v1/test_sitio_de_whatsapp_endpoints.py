"""
Invitar por WhatsApp desde el asistente de la partida rápida, de punta a punta sobre
PostgreSQL (ADR-067, 15 dic 2026).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| X1   | Ana guarda la partida sin empezar, prepara un sitio y  | 201 `prepared`; el enlace sale; vista  |
|      | pide su enlace; Juan lo abre y entra antes de          | previa CLOSED y entrar 409 CLOSED;     |
|      | confirmarlo; Ana lo confirma; Juan entra               | confirmado, OPEN con la blanca y entra |
| X2   | Ana cierra el formulario: quita el sitio               | Su enlace, REVOKED                     |
| X3   | Ana cancela el asistente (DELETE de la partida)        | 204; la partida, 404; su enlace,       |
|      |                                                        | REVOKED; empezada, 409                 |
| X4   | «Confirmar e iniciar» con el id de la guardada         | 201 en juego, con el sitio; con uno sin|
|      |                                                        | confirmar, 409 SLOT_NOT_CONFIRMED      |
| X5   | Confirmar con una barra que el campo no tiene / sin    | 422 / 422 / 409 SLOT_NOT_AVAILABLE     |
|      | barra / algo que no es un sitio                        |                                        |
"""

import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import set_auth_cookies, sql_en_la_bd_de_test
from tests.integration.api.v1.test_enlaces_personales_endpoints import (
    ENLACES,
    PARTIDAS,
    _detalle,
    _enlace,
    _entra,
    _partida,
    _persona,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _prepara(client, ana, partida, sitio=None):
    set_auth_cookies(client, ana["cookies"])
    sitio = sitio or str(uuid.uuid4())
    r = await client.post(f"{PARTIDAS}/{partida}/participants/slot", json={"participant_id": sitio})
    return sitio, r


async def _confirma(client, ana, partida, sitio, **mas):
    set_auth_cookies(client, ana["cookies"])
    datos = {"first_name": "Juan", "last_name": "Pérez", "tee_color": "WHITE"}
    datos["tee_gender"] = "MALE"
    datos.update(mas)
    datos = {k: v for k, v in datos.items() if v is not None}
    return await client.patch(f"{PARTIDAS}/{partida}/participants/{sitio}/slot", json=datos)


async def _vista(client, token):
    client.cookies.clear()
    return (await client.get(f"{ENLACES}/{token}")).json()


class TestElSitioDeWhatsApp:
    async def test_prepare_link_then_confirm_join_opens(self, client: AsyncClient):
        """
        X1. Given la partida sin empezar de Ana
        When: prepara un sitio, pide su enlace; Juan lo abre y entra; Ana lo confirma; Juan
              entra
        Then: 201 `prepared`; el enlace sale antes de confirmar; CLOSED y 409 CLOSED sin
              confirmar; confirmado, OPEN con la blanca, y Juan entra en su sitio
        """
        ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
        # El sitio no lleva hándicap: en un Stableford, el de su perfil (si no, 400)
        await sql_en_la_bd_de_test(
            "update users set handicap = 18.0 where id = :u", u=juan["user"]["id"]
        )
        partida = await _partida(client, ana)

        sitio, preparado = await _prepara(client, ana, partida)
        enlace = await _enlace(client, ana, partida, sitio)
        token = enlace.json()["token"]
        antes = await _vista(client, token)
        temprano = await _entra(client, juan, token)
        confirmado = await _confirma(client, ana, partida, sitio)
        despues = await _vista(client, token)
        entra = await _entra(client, juan, token)

        assert preparado.status_code == 201, preparado.text
        suyo = next(p for p in preparado.json()["participants"] if p["participant_id"] == sitio)
        assert (suyo["prepared"], suyo["first_name"], suyo["tee_color"]) == (True, None, None)
        assert enlace.status_code == 200, enlace.text
        assert antes["state"] == "CLOSED"
        assert (temprano.status_code, temprano.json()["reason"]) == (409, "CLOSED")
        assert confirmado.status_code == 200, confirmado.text
        assert (despues["state"], despues["tee_color"]) == ("OPEN", "WHITE")
        assert entra.status_code == 200, entra.text
        jugador = next(
            p
            for p in (await _detalle(client, ana, partida))["participants"]
            if p["user_id"] == juan["user"]["id"]
        )
        assert (jugador["tee_color"], jugador["slot_name"]) == ("WHITE", "Juan Pérez")

    async def test_remove_prepared_slot_revokes_link(self, client: AsyncClient):
        """
        X2. Given un sitio preparado con su enlace
        When: Ana cierra el formulario sin enviar (quita el sitio)
        Then: su enlace queda anulado
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]

        set_auth_cookies(client, ana["cookies"])
        quitado = await client.delete(f"{PARTIDAS}/{partida}/participants/{sitio}")

        assert quitado.status_code == 200, quitado.text
        assert (await _vista(client, token))["state"] == "REVOKED"

    async def test_delete_pending_match_revokes_its_links(self, client: AsyncClient):
        """
        X3. Given la partida sin empezar de Ana con un sitio confirmado y su enlace enviado
        When: Ana cancela el asistente (DELETE de la partida), y lo intenta con una empezada
        Then: 204; la partida ya no existe; el enlace, REVOKED; la empezada, 409
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        token = (await _enlace(client, ana, partida, sitio)).json()["token"]
        empezada = await _partida(client, ana)
        set_auth_cookies(client, ana["cookies"])
        await client.post(f"{PARTIDAS}/{empezada}/start", json={"scorer_ids": [ana["user"]["id"]]})

        set_auth_cookies(client, ana["cookies"])
        borrada = await client.delete(f"{PARTIDAS}/{partida}")
        leida = await client.get(f"{PARTIDAS}/{partida}")
        no_se_borra = await client.delete(f"{PARTIDAS}/{empezada}")

        assert borrada.status_code == 204, borrada.text
        assert leida.status_code == 404
        assert (await _vista(client, token))["state"] == "REVOKED"
        assert no_se_borra.status_code == 409, no_se_borra.text

    async def test_start_saved_pending_with_its_slot(self, client: AsyncClient):
        """
        X4. Given la partida sin empezar del asistente, con un sitio (y otra con uno sin
            confirmar)
        When: «Confirmar e iniciar» con su id
        Then: 201 en juego con el sitio; la del sitio sin confirmar, 409 SLOT_NOT_CONFIRMED
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        await _confirma(client, ana, partida, sitio)
        otra = await _partida(client, ana)
        await _prepara(client, ana, otra)
        campo = (await _detalle(client, ana, partida))["golf_course_id"]

        def _inicio(quick_match_id):
            return {
                "quick_match_id": quick_match_id,
                "golf_course_id": campo,
                "scoring_format": "STABLEFORD",
                "participants": [],
                "scorer_user_ids": [ana["user"]["id"]],
            }

        set_auth_cookies(client, ana["cookies"])
        iniciada = await client.post(f"{PARTIDAS}/start", json=_inicio(partida))
        sin_confirmar = await client.post(f"{PARTIDAS}/start", json=_inicio(otra))

        assert iniciada.status_code == 201, iniciada.text
        assert iniciada.json()["status"] == "IN_PROGRESS"
        assert sitio in {p["participant_id"] for p in iniciada.json()["participants"]}
        assert (sin_confirmar.status_code, sin_confirmar.json()["error_code"]) == (
            409,
            "SLOT_NOT_CONFIRMED",
        )

    @pytest.mark.parametrize("caso", ["barra_ajena", "sin_barra", "no_es_sitio"])
    async def test_confirm_invalid_slot_refused(self, client: AsyncClient, caso):
        """
        X5. Given un sitio preparado
        When: se confirma con una barra que el campo no tiene, sin barra, o algo que no es un
              sitio (el propio creador)
        Then: 422 / 422 / 409 SLOT_NOT_AVAILABLE
        """
        ana = await _persona(client, "Ana")
        partida = await _partida(client, ana)
        sitio, _ = await _prepara(client, ana, partida)
        objetivo, mas, esperado = {
            "barra_ajena": (sitio, {"tee_color": "RED", "tee_gender": "FEMALE"}, 422),
            "sin_barra": (sitio, {"tee_color": None, "tee_gender": None}, 422),
            "no_es_sitio": (ana["user"]["id"], {}, 409),
        }[caso]

        r = await _confirma(client, ana, partida, objetivo, **mas)

        assert r.status_code == esperado, r.text
        if caso == "no_es_sitio":
            assert r.json()["error_code"] == "SLOT_NOT_AVAILABLE"
