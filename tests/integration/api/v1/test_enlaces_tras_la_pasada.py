"""
Decisiones del dueño tras la pasada en el Kind (11 dic 2026; ADR-066).

| Caso | Situación                                                  | Resultado                     |
|------|------------------------------------------------------------|-------------------------------|
| D3   | Quitado por el organizador y luego re-invitado             | El enlace le deja entrar;     |
|      |                                                            | readmitido, invitación aceptada|
"""

import pytest
from httpx import AsyncClient

from tests.conftest import set_auth_cookies, sql_en_la_bd_de_test
from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import (
    ENLACES,
    _enlace,
    _entra,
    _persona,
    _torneo,
)
from tests.integration.api.v1.test_huecos_reservados_endpoints import _con_token

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _fila(torneo_id, persona):
    return (
        await sql_en_la_bd_de_test(
            "select id, status, removed_by_organizer, joined_via_link_id from enrollments "
            "where competition_id = :c and user_id = :u",
            c=torneo_id,
            u=persona["user"]["id"],
        )
    ).first()


class TestQuitadoYReinvitado:
    async def test_an_invitation_from_before_the_removal_does_not_open_it(
        self, client: AsyncClient
    ):
        """
        D3b. Given Bea quitada por Ana con una invitación suya de ANTES de quitarla
        When: Bea entra con el enlace
        Then: 409 CLOSED: solo le readmite una invitación de después de quitarla
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(
            f"/api/v1/enrollments/{(await _fila(torneo['id'], bea)).id}/remove"
        )
        assert quitar.status_code == 200, quitar.text
        set_auth_cookies(client, ana["cookies"])
        invitada = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )
        assert invitada.status_code == 201, invitada.text
        # Que se mandó antes de quitarla
        await sql_en_la_bd_de_test(
            "update invitations set created_at = (select removed_at - interval '1 minute' "
            "from enrollments where competition_id = :c and user_id = :u) where id = :i",
            c=torneo["id"],
            u=bea["user"]["id"],
            i=invitada.json()["id"],
        )

        vuelve = await _entra(client, bea, enlace["token"])

        assert vuelve.status_code == 409, vuelve.text
        assert vuelve.json()["reason"] == "CLOSED"

    async def test_removed_then_invited_again_enters_with_the_link(self, client: AsyncClient):
        """
        D3. Given Bea entró con el enlace, Ana la quitó y luego la volvió a invitar
        When: Bea entra con el enlace
        Then: dentro (200), sin la marca de quitada, y su invitación aceptada
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        assert (await _entra(client, bea, enlace["token"])).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        quitar = await client.post(
            f"/api/v1/enrollments/{(await _fila(torneo['id'], bea)).id}/remove"
        )
        assert quitar.status_code == 200, quitar.text
        assert (await _entra(client, bea, enlace["token"])).status_code == 409
        set_auth_cookies(client, ana["cookies"])
        invitada = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": bea["user"]["id"]},
        )
        assert invitada.status_code == 201, invitada.text

        vuelve = await _entra(client, bea, enlace["token"])

        assert vuelve.status_code == 200, vuelve.text
        fila = await _fila(torneo["id"], bea)
        assert (fila.status, fila.removed_by_organizer) == ("APPROVED", False)
        estado = await sql_en_la_bd_de_test(
            "select status from invitations where id = :i", i=invitada.json()["id"]
        )
        assert estado.scalar() == "ACCEPTED"


async def _aprobacion(client, persona, link_id, valor: bool):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(f"{ENLACES}/{link_id}/approval", json={"requires_approval": valor})


class TestSolicitudQuePasaAlEnlaceNuevo:
    async def test_request_moves_to_the_new_link_and_enters_on_turning_it_off(
        self, client: AsyncClient
    ):
        """
        D4. Given la aprobación encendida; Bea pidió entrar por el enlace A; Ana saca otro (B)
        When: Bea vuelve a pedir por B y Ana apaga la aprobación en B
        Then: su solicitud pasa a B y entra (approved_count 1)
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        torneo = await _torneo(client, ana)
        a = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, a["id"], True)
        await _entra(client, bea, a["token"])
        set_auth_cookies(client, ana["cookies"])
        b = (await client.post(f"{ENLACES}/{a['id']}/rotate")).json()

        otra_vez = await _entra(client, bea, b["token"])
        por_b = (await _fila(torneo["id"], bea)).joined_via_link_id
        apagada = await _aprobacion(client, ana, b["id"], False)

        assert otra_vez.json()["pending_approval"] is True
        assert str(por_b) == b["id"]
        assert apagada.json()["approved_count"] == 1
        assert (await _fila(torneo["id"], bea)).status == "APPROVED"


class TestAvisoTrasAprobarEnBloque:
    @pytest.fixture(autouse=True)
    def _avisos_encendidos(self, monkeypatch):
        """Con los avisos al móvil encendidos: sin ellos no se encola nada."""
        from src.config.configuracion_de_push import ConfiguracionDePush
        from src.config.settings import Settings

        monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))

    async def test_bulk_entry_turns_the_request_notice_into_joined_silently(
        self, client: AsyncClient
    ):
        """
        D5. Given Ana con móvil y la aprobación encendida; Bea pidió entrar por el enlace
        When: Ana apaga la aprobación y Bea entra sola
        Then: en la Actividad de Ana, «Bea se ha unido» en lugar de «pide entrar», y ninguna
              alerta «se ha unido» en la cola
        """
        ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
        await _con_token(client, ana)
        torneo = await _torneo(client, ana)
        enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
        await _aprobacion(client, ana, enlace["id"], True)
        await _entra(client, bea, enlace["token"])

        apagada = await _aprobacion(client, ana, enlace["id"], False)

        assert apagada.json()["approved_count"] == 1
        tipos = (
            (
                await sql_en_la_bd_de_test(
                    "select type from activity_events where user_id = :u and type like 'INVITE_LINK_%'",
                    u=ana["user"]["id"],
                )
            )
            .scalars()
            .all()
        )
        assert tipos == ["INVITE_LINK_JOINED"]
        alertas = await sql_en_la_bd_de_test(
            "select count(*) from push_outbox where user_id = :u and kind = 'ALERT' "
            "and reason = 'INVITE_LINK_JOINED'",
            u=ana["user"]["id"],
        )
        assert alertas.scalar() == 0


class TestNombresLimpios:
    async def test_quick_match_and_slot_names_are_cleaned_on_saving(self, client: AsyncClient):
        """
        D6. Given Ana crea una partida «<script>Sábado</script>» con un hueco «<b>Juan</b>
            <3 Pérez»
        When: se guardan y se ve el enlace
        Then: los nombres, limpios como el de un torneo; la vista previa de su enlace
              personal no nombra el hueco (ADR-067)
        """
        from tests.conftest import create_admin_user
        from tests.integration.api.v1.test_quick_match_endpoints import (
            _create_approved_golf_course,
        )

        ana = await _persona(client, "Ana")
        admin = await create_admin_user(
            client, f"limpio_{ana['user']['id'][:6]}@test.com", "P@ssw0rd123!", "Ad", "Min"
        )
        campo = await _create_approved_golf_course(client, admin, ana)
        set_auth_cookies(client, ana["cookies"])
        partida = await client.post(
            "/api/v1/quick-matches",
            json={
                "golf_course_id": campo,
                "scoring_format": "STABLEFORD",
                "name": "<script>Sábado</script>",
            },
        )
        assert partida.status_code == 201, partida.text
        hueco = await client.post(
            f"/api/v1/quick-matches/{partida.json()['id']}/participants/guest",
            json={
                "first_name": "<b>Juan</b>",
                "last_name": "<3 Pérez",
                "tee_color": "WHITE",
                "tee_gender": "MALE",
                "reserved_for_link": True,
            },
        )
        assert hueco.status_code == 201, hueco.text
        invitado = next(p for p in hueco.json()["participants"] if p["is_guest"])
        set_auth_cookies(client, ana["cookies"])
        enlace = (
            await client.post(
                ENLACES,
                json={
                    "target_kind": "QUICK_MATCH",
                    "target_id": partida.json()["id"],
                    "personal_for": invitado["participant_id"],
                },
            )
        ).json()

        client.cookies.clear()
        vista = (await client.get(f"{ENLACES}/{enlace['token']}")).json()

        assert partida.json()["name"] == "Sábado"
        assert (invitado["first_name"], invitado["last_name"]) == ("Juan", "<3 Pérez")
        assert vista["target_name"] == "Sábado"
        assert "Juan" not in str(vista) and "Pérez" not in str(vista)

    @pytest.mark.parametrize("guardado", ["<Juan>", "<b>", "\u200b"])
    async def test_a_match_saved_with_an_old_name_still_loads(self, client, guardado):
        """
        D6b. Given una partida con un invitado guardado antes de limpiar los nombres
             («<Juan>», «<b>», anchura cero)
        When: se pide la partida
        Then: 200, con el nombre tal cual: limpiar es al entrar, no al leer
        """
        from tests.conftest import create_admin_user
        from tests.integration.api.v1.test_quick_match_endpoints import (
            _create_approved_golf_course,
        )

        ana = await _persona(client, "Ana")
        admin = await create_admin_user(
            client, f"viejo_{ana['user']['id'][:6]}@test.com", "P@ssw0rd123!", "Ad", "Min"
        )
        campo = await _create_approved_golf_course(client, admin, ana)
        set_auth_cookies(client, ana["cookies"])
        partida = (
            await client.post(
                "/api/v1/quick-matches",
                json={"golf_course_id": campo, "scoring_format": "STABLEFORD"},
            )
        ).json()["id"]
        r = await client.post(
            f"/api/v1/quick-matches/{partida}/participants/guest",
            json={"first_name": "Juan", "last_name": "Pérez"},
        )
        assert r.status_code == 201, r.text
        await sql_en_la_bd_de_test(
            "update quick_matches set participants = (select jsonb_agg(case when "
            "p->>'user_id' is null then jsonb_set(p, '{first_name}', to_jsonb(cast(:n as text))) "
            "else p end) from jsonb_array_elements(participants) p) where id = :id",
            n=guardado,
            id=partida,
        )

        set_auth_cookies(client, ana["cookies"])
        leida = await client.get(f"/api/v1/quick-matches/{partida}")

        assert leida.status_code == 200, leida.text
        invitado = next(p for p in leida.json()["participants"] if p["is_guest"])
        assert invitado["first_name"] == guardado

    async def test_a_guest_name_that_is_only_tags_gets_a_clear_422(self, client: AsyncClient):
        """D6c. Given un invitado «<Ana>» / When se añade / Then 422 con un mensaje claro."""
        from tests.conftest import create_admin_user
        from tests.integration.api.v1.test_quick_match_endpoints import (
            _create_approved_golf_course,
        )

        ana = await _persona(client, "Ana")
        admin = await create_admin_user(
            client, f"etiq_{ana['user']['id'][:6]}@test.com", "P@ssw0rd123!", "Ad", "Min"
        )
        campo = await _create_approved_golf_course(client, admin, ana)
        set_auth_cookies(client, ana["cookies"])
        partida = (
            await client.post(
                "/api/v1/quick-matches",
                json={"golf_course_id": campo, "scoring_format": "STABLEFORD"},
            )
        ).json()["id"]

        r = await client.post(
            f"/api/v1/quick-matches/{partida}/participants/guest",
            json={"first_name": "<Ana>", "last_name": "Pérez"},
        )

        assert r.status_code == 422, r.text
        assert "etiquetas" in r.text
