"""
Compartir tarjetas, la clasificación de una partida rápida y las estadísticas, de punta a punta
sobre PostgreSQL (ADR-069, API-2).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| A19  | Tarjeta propia y de un invitado de una partida rápida  | 201; la imagen, PNG                    |
| A16  | Clasificación de una rápida en juego / terminada       | 409 NOT_FINISHED / 201                 |
| A20  | Tarjeta de alguien que no está                         | 404 SHARE_TARGET_NOT_FOUND             |
| A21  | Tarjeta sin hoyos                                      | 409 NO_SCORES                          |
| A22  | Estadísticas con destino                               | 422 SHARE_NOT_SUPPORTED                |
| A23  | Estadísticas sin vueltas / con una vuelta              | 409 NO_SCORES / 201                    |
| C2   | Ficha de una rápida con sesión                         | `open_path` a su vista de solo lectura |
| R1-3 | Ficha de unas estadísticas: el dueño / otro (también   | `/stats` / `/players/{dueño}` / nada / |
|      | bloqueándole, o con la actividad apagada) / al que el  | nada; sin sesión, nada                 |
|      | dueño bloqueó / con la cuenta desactivada              |                                        |
| A17  | Tarjeta de un partido de una Ryder privada ajena       | 404                                    |
| A21  | Tarjeta de un jugador de la Ryder sin hoyos            | 409 NO_SCORES                          |
| G2   | Un invitado no tiene cuenta que anonimizar             | Su sitio, vacío en `player_ids`        |
"""

import io
import uuid

import pytest
from httpx import AsyncClient
from PIL import Image

from tests.conftest import (
    create_admin_user,
    create_authenticated_user,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.test_compartir_clasificaciones_endpoints import (
    _partido_privado_terminado,
)
from tests.integration.api.v1.test_quick_match_endpoints import _create_approved_golf_course

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "P@ssw0rd123!"
SHARES = "/api/v1/shares"
RAPIDAS = "/api/v1/quick-matches"


async def _persona(client: AsyncClient, nombre: str) -> dict:
    return await create_authenticated_user(
        client, f"tarj_{nombre.lower()}_{uuid.uuid4().hex[:6]}@test.com", CLAVE, nombre, "Prueba"
    )


async def _rapida(client: AsyncClient, hoyos: int = 18, terminar: bool = True) -> dict:
    """Una partida rápida Stableford de Ana con un invitado, con `hoyos` anotados."""
    admin = await create_admin_user(
        client, f"tarj_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Prueba"
    )
    ana = await _persona(client, "Ana")
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(RAPIDAS, json={"golf_course_id": campo, "scoring_format": "STABLEFORD"})
    ).json()["id"]
    invitado = await client.post(
        f"{RAPIDAS}/{partida}/participants/guest",
        json={
            "first_name": "Pepe",
            "last_name": "Ruiz",
            "handicap": 12.0,
            "tee_color": "YELLOW",
            "tee_gender": "MALE",
        },
    )
    assert invitado.status_code in (200, 201), invitado.text
    participantes = invitado.json()["participants"]
    pepe = next(p for p in participantes if p.get("is_guest"))["participant_id"]
    empezada = await client.post(
        f"{RAPIDAS}/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]}
    )
    assert empezada.status_code == 200, empezada.text
    for hoyo in range(1, hoyos + 1):
        await client.post(f"{RAPIDAS}/{partida}/holes/{hoyo}/score", json={"score": 4})
        await client.post(
            f"{RAPIDAS}/{partida}/participants/{pepe}/holes/{hoyo}/score", json={"score": 5}
        )
    if terminar:
        terminada = await client.post(f"{RAPIDAS}/{partida}/complete")
        assert terminada.status_code == 200, terminada.text
    return {"ana": ana, "partida": partida, "pepe": pepe}


async def _comparte(client, persona, **cuerpo):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(SHARES, json={"theme": "light"} | cuerpo)


async def test_a19_share_own_and_guest_cards_of_a_quick_match(client: AsyncClient):
    """
    Given: una partida rápida terminada de Ana con un invitado
    When: Ana comparte su tarjeta y la del invitado
    Then: 201 las dos; la imagen es un PNG; el invitado no deja cuenta en `player_ids`
    """
    montaje = await _rapida(client)
    ana = montaje["ana"]

    suya = await _comparte(
        client,
        ana,
        kind="SCORECARD",
        scope="QUICK_MATCH",
        target_id=montaje["partida"],
        subject_id=ana["user"]["id"],
    )
    del_invitado = await _comparte(
        client,
        ana,
        kind="SCORECARD",
        scope="QUICK_MATCH",
        target_id=montaje["partida"],
        subject_id=montaje["pepe"],
    )

    assert (suya.status_code, del_invitado.status_code) == (201, 201), del_invitado.text
    imagen = await client.get(suya.json()["image_paths"]["dark"])
    assert Image.open(io.BytesIO(imagen.content)).size == (1200, 630)
    filas = await sql_en_la_bd_de_test(
        # La del invitado, la segunda que se creó
        "SELECT player_ids FROM shares WHERE kind = 'SCORECARD' ORDER BY created_at DESC LIMIT 1"
    )
    (guardado,) = filas.all()
    assert guardado.player_ids == [""]


async def test_a16_c2_quick_match_standings_only_when_finished(client: AsyncClient):
    """
    Given: una partida rápida en juego, que luego termina
    When: Ana comparte su clasificación antes y después
    Then: 409 NOT_FINISHED y luego 201; la ficha con sesión abre su vista de solo lectura
    """
    montaje = await _rapida(client, terminar=False)
    ana, partida = montaje["ana"], montaje["partida"]

    antes = await _comparte(client, ana, kind="STANDINGS", scope="QUICK_MATCH", target_id=partida)
    await client.post(f"{RAPIDAS}/{partida}/complete")
    despues = await _comparte(client, ana, kind="STANDINGS", scope="QUICK_MATCH", target_id=partida)

    assert antes.status_code == 409 and antes.json()["reason"] == "NOT_FINISHED", antes.text
    assert despues.status_code == 201, despues.text
    referencia = despues.json()["url"].rsplit("/c/", 1)[1]
    ficha = await client.get(f"{SHARES}/{referencia}")
    assert ficha.json()["open_path"] == f"/quick-matches/{partida}/shared"


async def test_a20_a21_card_of_someone_not_there_or_without_holes(client: AsyncClient):
    """
    Given: una partida rápida en juego sin ningún hoyo
    When: Ana comparte la tarjeta de alguien que no está, y la suya
    Then: 404 y 409 NO_SCORES
    """
    montaje = await _rapida(client, hoyos=0, terminar=False)
    ana, partida = montaje["ana"], montaje["partida"]

    ajeno = await _comparte(
        client,
        ana,
        kind="SCORECARD",
        scope="QUICK_MATCH",
        target_id=partida,
        subject_id=str(uuid.uuid4()),
    )
    vacia = await _comparte(
        client,
        ana,
        kind="SCORECARD",
        scope="QUICK_MATCH",
        target_id=partida,
        subject_id=ana["user"]["id"],
    )

    assert ajeno.status_code == 404, ajeno.text
    assert vacia.status_code == 409 and vacia.json()["reason"] == "NO_SCORES", vacia.text


async def test_a22_a23_stats_are_only_the_sharers_own(client: AsyncClient):
    """
    Given: una cuenta sin vueltas, que luego juega una rápida entera
    When: comparte sus estadísticas con un destino, sin vueltas, y después
    Then: 422 SHARE_NOT_SUPPORTED, 409 NO_SCORES y 201
    """
    bea = await _persona(client, "Bea")
    con_destino = await _comparte(
        client, bea, kind="STATS", scope="PROFILE", target_id=str(uuid.uuid4())
    )
    sin_vueltas = await _comparte(client, bea, kind="STATS", scope="PROFILE")
    montaje = await _rapida(client)

    con_una = await _comparte(client, montaje["ana"], kind="STATS", scope="PROFILE")

    assert con_destino.status_code == 422, con_destino.text
    assert con_destino.json()["error_code"] == "SHARE_NOT_SUPPORTED"
    assert sin_vueltas.status_code == 409 and sin_vueltas.json()["reason"] == "NO_SCORES"
    assert con_una.status_code == 201, con_una.text
    referencia = con_una.json()["url"].rsplit("/c/", 1)[1]
    ficha = await client.get(f"{SHARES}/{referencia}")
    # La lee quien las compartió (su sesión, la última puesta)
    assert ficha.json()["open_path"] == "/stats"
    assert ficha.json()["label"] == "Estadísticas"


def _csrf(persona: dict) -> dict:
    return {"X-CSRF-Token": persona["cookies"].get("csrf_token", "")}


async def test_r1_r3_shared_stats_open_the_stats_or_the_profile(client: AsyncClient):
    """
    Given: unas estadísticas compartidas por Ana, que bloqueó a Carla; Bea bloqueó a Ana
    When: las abren Ana, Bea, Carla y nadie con sesión; Bea otra vez cuando Ana deja de
        compartir su actividad, y cuando un admin desactiva su cuenta
    Then: `/stats` a Ana; `/players/{Ana}` a Bea (también con la actividad apagada); nada a
        Carla ni sin sesión; nada a Bea con la cuenta desactivada
    """
    montaje = await _rapida(client)
    ana = montaje["ana"]
    bea, carla = await _persona(client, "Bea"), await _persona(client, "Carla")
    admin = await create_admin_user(
        client, f"tarj_adm2_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Prueba"
    )
    compartida = await _comparte(client, ana, kind="STATS", scope="PROFILE")
    assert compartida.status_code == 201, compartida.text
    ficha = f"{SHARES}/{compartida.json()['url'].rsplit('/c/', 1)[1]}"
    perfil = f"/players/{ana['user']['id']}"
    for quien, a_quien in ((ana, carla), (bea, ana)):
        set_auth_cookies(client, quien["cookies"])
        bloqueo = await client.post(
            f"/api/v1/friends/{a_quien['user']['id']}/block", headers=_csrf(quien)
        )
        assert bloqueo.status_code in (200, 201), bloqueo.text

    async def abre(persona):
        client.cookies.clear()
        if persona is not None:
            set_auth_cookies(client, persona["cookies"])
        # La ficha se sigue viendo entera: solo cambia a dónde lleva (revisión)
        leida = await client.get(ficha)
        assert leida.status_code == 200, leida.text
        assert leida.json()["state"] == "OK", leida.text
        return leida.json()["open_path"]

    vistas = [await abre(p) for p in (ana, bea, carla, None)]
    set_auth_cookies(client, ana["cookies"])
    apagada = await client.put(
        "/api/v1/social/activity-sharing", json={"enabled": False}, headers=_csrf(ana)
    )
    assert apagada.status_code == 200, apagada.text
    con_la_actividad_apagada = await abre(bea)
    client.cookies.clear()
    desactivada = await client.put(
        f"/api/v1/admin/users/{ana['user']['id']}/active",
        json={"is_active": False},
        cookies=admin["cookies"],
        headers=_csrf(admin),
    )
    assert desactivada.status_code == 204, desactivada.text

    assert vistas == ["/stats", perfil, None, None]
    assert con_la_actividad_apagada == perfil
    assert await abre(bea) is None


async def test_a17_a21_ryder_cards_private_and_without_holes(client: AsyncClient):
    """
    Given: un partido terminado de una Ryder privada en juego, sin hoyos anotados
    When: una ajena comparte la tarjeta del organizador, y él la suya
    Then: 404 a la ajena; 409 NO_SCORES al organizador
    """
    montaje, partido = await _partido_privado_terminado(client)
    organizador = montaje["creador"]
    ajena = await _persona(client, "Rita")
    cuerpo = {
        "kind": "SCORECARD",
        "scope": "RYDER_MATCH",
        "target_id": partido,
        "subject_id": organizador["user"]["id"],
    }

    de_fuera = await _comparte(client, ajena, **cuerpo)
    suya = await _comparte(client, organizador, **cuerpo)

    assert de_fuera.status_code == 404, de_fuera.text
    assert suya.status_code == 409 and suya.json()["reason"] == "NO_SCORES", suya.text
