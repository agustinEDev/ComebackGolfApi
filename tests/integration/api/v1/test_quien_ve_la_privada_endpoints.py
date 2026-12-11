"""
Los datos de un torneo privado por su id solo para quien está o está invitado; al resto,
el mismo 404 que si no existiera (decisión del dueño, 11 dic 2026; ADR-066).

| Caso | Quien mira                                         | Ficha y lo que cuelga de ella |
|------|----------------------------------------------------|-------------------------------|
| P1   | ajeno (sin nada), en cada ruta                     | 404, como si no existiera     |
| P2   | el organizador, en cada ruta                       | no es la puerta (no 404)      |
| P3   | invitado sin responder; solo con su solicitud       | 200; 404 (ve lo del enlace)   |
| P4   | quitado por el organizador                         | 404 la ficha                  |
| P5   | ajeno, en uno público                              | 200 la ficha                  |
| P6   | un torneo que no existe                            | el mismo 404 que P1           |
| P7   | la vista previa y la tarjeta del enlace; el resumen| sin cambios: públicos         |
"""

import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import (
    add_one_session,
    create_competition,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import (
    ENLACES,
    _enlace,
    _entra,
    _persona,
    _torneo,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

POR_TORNEO = [
    "/api/v1/competitions/{c}",
    "/api/v1/competitions/{c}/golf-courses",
    "/api/v1/competitions/{c}/course-tees",
    "/api/v1/competitions/{c}/schedule",
    "/api/v1/competitions/{c}/draft",
    "/api/v1/competitions/{c}/groups/me",
    "/api/v1/competitions/{c}/enrollments",
    "/api/v1/competitions/{c}/invitations",
]
# Las partidas de una franja son lo jugado: su regla, con la llave de la Actividad
POR_RONDA = ["/api/v1/competitions/rounds/{r}/envelopes"]


async def _montaje(client):
    """El torneo privado de Ana con una sesión, Bea dentro por el enlace y Eva ajena."""
    ana, bea, eva = [await _persona(client, n) for n in ("Ana", "Bea", "Eva")]
    torneo = await _torneo(client, ana)
    ronda = await add_one_session(client, ana["cookies"], torneo)
    enlace = await _enlace(client, ana, "COMPETITION", torneo["id"])
    assert (await _entra(client, bea, enlace["token"])).status_code == 200
    fila = await sql_en_la_bd_de_test(
        "select id from enrollments where competition_id = :c and user_id = :u",
        c=torneo["id"],
        u=bea["user"]["id"],
    )
    inscripcion = str(fila.scalar_one())
    return ana, bea, eva, torneo, ronda["id"], enlace, inscripcion


def _rutas(torneo, ronda, inscripcion):
    return [
        *(r.format(c=torneo["id"]) for r in POR_TORNEO),
        *(r.format(r=ronda) for r in POR_RONDA),
        f"/api/v1/enrollments/{inscripcion}/tees",
    ]


async def _get(client, persona, ruta):
    set_auth_cookies(client, persona["cookies"])
    return await client.get(ruta)


class TestLaPuertaDeLaPrivada:
    async def test_outsider_gets_404_and_organiser_passes_the_door(self, client: AsyncClient):
        """
        P1, P2. Given el torneo privado de Ana con una sesión y la inscripción de Bea
        When: Eva (ajena) y Ana piden cada ruta por su id
        Then: Eva, 404 «… not found» en todas; Ana pasa la puerta en todas (no 404)
        """
        ana, _bea, eva, torneo, ronda, _enl, inscripcion = await _montaje(client)

        for ruta in _rutas(torneo, ronda, inscripcion):
            de_eva, de_ana = await _get(client, eva, ruta), await _get(client, ana, ruta)

            assert de_eva.status_code == 404, (ruta, de_eva.text)
            assert de_eva.json()["detail"].endswith("not found"), ruta
            # Ana pasa la puerta: si la ruta da 404, es la suya (p. ej. sin sorteo), no esta
            puerta = de_ana.status_code == 404 and de_ana.json()["detail"].endswith("not found")
            assert not puerta, (ruta, de_ana.text)

    async def test_requester_and_invitee_see_it_and_who_was_removed_does_not(
        self, client: AsyncClient
    ):
        """
        P3, P4. Given Carla con su solicitud pendiente (aprobación encendida), Dora invitada
            sin responder, y Bea quitada por Ana
        When: piden la ficha
        Then: Dora, 200; Carla (solo su solicitud: ve lo del enlace) y Bea, 404
        """
        ana, bea, _eva, torneo, _ronda, enlace, inscripcion = await _montaje(client)
        carla, dora = await _persona(client, "Carla"), await _persona(client, "Dora")
        set_auth_cookies(client, ana["cookies"])
        await client.post(f"{ENLACES}/{enlace['id']}/approval", json={"requires_approval": True})
        assert (await _entra(client, carla, enlace["token"])).json()["pending_approval"]
        set_auth_cookies(client, ana["cookies"])
        invitada = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations",
            json={"invitee_user_id": dora["user"]["id"]},
        )
        assert invitada.status_code == 201, invitada.text
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"/api/v1/enrollments/{inscripcion}/remove")).status_code == 200

        ficha = f"/api/v1/competitions/{torneo['id']}"
        codigos = [(await _get(client, p, ficha)).status_code for p in (carla, dora, bea)]

        assert codigos == [404, 200, 404]

    async def test_public_tournament_is_seen_by_anyone(self, client: AsyncClient):
        """P5. Given un torneo público / When un ajeno pide la ficha / Then 200."""
        ana, eva = await _persona(client, "Ana"), await _persona(client, "Eva")
        publico = await create_competition(client, ana["cookies"])

        assert (await _get(client, eva, f"/api/v1/competitions/{publico['id']}")).status_code == 200

    async def test_hidden_and_missing_answer_the_same(self, client: AsyncClient):
        """P6. Given un privado ajeno y un id que no existe / When la ficha / Then mismo 404."""
        _ana, _bea, eva, torneo, _ronda, _enl, _ins = await _montaje(client)
        falso = str(uuid.uuid4())

        oculto = await _get(client, eva, f"/api/v1/competitions/{torneo['id']}")
        no_existe = await _get(client, eva, f"/api/v1/competitions/{falso}")

        ronda_falsa = await _get(client, eva, f"/api/v1/competitions/rounds/{falso}/envelopes")

        assert (oculto.status_code, no_existe.status_code, ronda_falsa.status_code) == (
            404,
            404,
            404,
        )
        assert ronda_falsa.json()["detail"] == f"Round {falso} not found"
        assert oculto.json()["detail"].replace(torneo["id"], "X") == no_existe.json()[
            "detail"
        ].replace(falso, "X")

    async def test_link_preview_and_card_stay_public(self, client: AsyncClient):
        """P7. Given el enlace del privado / When la vista previa, la tarjeta y el resumen / 200."""
        *_, eva, _t, _r, enlace, _i = await _montaje(client)

        vista = await _get(client, eva, f"{ENLACES}/{enlace['token']}")
        client.cookies.clear()
        tarjeta = await client.get(f"{ENLACES}/{enlace['token']}/card")

        resumen = await client.get(f"/api/v1/competitions/{_t['id']}/summary")

        # El resumen sigue sin sesión: con él la clasificación pública sabe si es privada
        assert (vista.status_code, tarjeta.status_code, resumen.status_code) == (200, 200, 200)

    async def test_invited_by_verified_email_passes_the_door(self, client: AsyncClient):
        """
        P8. Given Dora invitada a su correo antes de darse de alta, luego con cuenta y el
            correo verificado (la invitación no lleva su cuenta)
        When: pide los campos del torneo (una ruta con la puerta)
        Then: pasa la puerta: 200
        """
        from tests.conftest import create_authenticated_user

        ana, _bea, _eva, torneo, _ronda, _enl, _ins = await _montaje(client)
        correo = f"qvp_dora_{uuid.uuid4().hex[:6]}@test.com"
        set_auth_cookies(client, ana["cookies"])
        invitada = await client.post(
            f"/api/v1/competitions/{torneo['id']}/invitations/by-email",
            json={"invitee_email": correo},
        )
        assert invitada.status_code == 201, invitada.text
        dora = await create_authenticated_user(client, correo, "P@ssw0rd123!", "Dora", "Correo")
        await sql_en_la_bd_de_test(
            "update users set email_verified = true where email = :e", e=correo
        )

        campos = await _get(client, dora, f"/api/v1/competitions/{torneo['id']}/golf-courses")

        assert campos.status_code == 200, campos.text

    async def test_hidden_and_missing_round_and_enrolment_answer_the_same(
        self, client: AsyncClient
    ):
        """
        P9. Given una ronda y una inscripción de un privado ajeno, y ids que no existen
        When: Eva pide los sobres de la ronda y las barras de la inscripción
        Then: el mismo 404 (salvo el id) en las dos: no se distingue oculto de inexistente
        """
        _ana, _bea, eva, _t, ronda, _enl, inscripcion = await _montaje(client)
        falso = str(uuid.uuid4())
        pares = [
            ("/api/v1/competitions/rounds/{}/envelopes", ronda),
            ("/api/v1/enrollments/{}/tees", inscripcion),
        ]

        for plantilla, oculto_id in pares:
            oculto = await _get(client, eva, plantilla.format(oculto_id))
            no_existe = await _get(client, eva, plantilla.format(falso))

            assert (oculto.status_code, no_existe.status_code) == (404, 404), plantilla
            assert oculto.json()["detail"].replace(oculto_id, "X") == no_existe.json()[
                "detail"
            ].replace(falso, "X")

    async def test_an_invitation_to_another_tournament_does_not_open_this_one(
        self, client: AsyncClient
    ):
        """
        P10. Given Dora invitada a otro privado de Ana, no a este
        When: pide los campos de este
        Then: 404: la invitación es de ese torneo, no de cualquiera
        """
        ana, _bea, _eva, torneo, _ronda, _enl, _ins = await _montaje(client)
        dora = await _persona(client, "Dora")
        otro = await create_competition(
            client,
            ana["cookies"],
            {
                "name": "Copa Otra",
                "start_date": torneo["start_date"],
                "end_date": torneo["end_date"],
                "main_country": "ES",
                "play_mode": "HANDICAP",
                "visibility": "PRIVATE",
            },
        )
        set_auth_cookies(client, ana["cookies"])
        invitada = await client.post(
            f"/api/v1/competitions/{otro['id']}/invitations",
            json={"invitee_user_id": dora["user"]["id"]},
        )
        assert invitada.status_code == 201, invitada.text

        campos = await _get(client, dora, f"/api/v1/competitions/{torneo['id']}/golf-courses")

        assert campos.status_code == 404, campos.text
