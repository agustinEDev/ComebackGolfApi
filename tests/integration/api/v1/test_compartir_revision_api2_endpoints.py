"""
Compartir tarjetas, partidas rápidas y estadísticas: lo que añadió la revisión de API-2, de
punta a punta sobre PostgreSQL (ADR-068).

| Caso | Situación                                              | Resultado                              |
|------|--------------------------------------------------------|----------------------------------------|
| A18  | Tarjeta de una partida de stroke play, validada        | 201; el día, el de su franja           |
| A17  | Tarjeta de la Ryder con un hoyo validado               | 201 con ese hoyo (la vista, minúsculas)|
| A19  | `subject_id` en mayúsculas                             | 201, el mismo participante             |
| C4   | Ficha e imagen de tarjeta, estadísticas y rápida       | Con sesión `open_path` (en las         |
|      |                                                        | estadísticas, `/stats`); sin, ninguno  |
| G1   | Borra su cuenta un jugador de una tarjeta compartida   | «Jugador» y fuera de `player_ids`      |
| M2   | Un amigo comparte la clasificación de una rápida       | El invitado, «Jugador» sin HCP         |
| M2   | Un amigo, la tarjeta del invitado; un ajeno, la rápida | 404 / 404                              |
| M2   | Jugador sin compartir su actividad                     | «Jugador» en la de otro; su tarjeta,   |
|      |                                                        | solo él (a otro, 404)                  |
"""

import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from PIL import Image

from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.conftest import (
    create_admin_user,
    create_authenticated_user,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.test_quick_match_endpoints import (
    _create_approved_golf_course,
    _make_friends,
)
from tests.integration.api.v1.test_scoring_endpoints import setup_match_in_progress
from tests.integration.api.v1.test_tee_group_scoring_endpoints import (
    _anotar,
    _con_partida,
    _marca_a,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "P@ssw0rd123!"
SHARES = "/api/v1/shares"
RAPIDAS = "/api/v1/quick-matches"


async def _persona(client: AsyncClient, nombre: str) -> dict:
    return await create_authenticated_user(
        client, f"rev_{nombre.lower()}_{uuid.uuid4().hex[:6]}@test.com", CLAVE, nombre, "Prueba"
    )


async def _comparte(client, persona, **cuerpo):
    set_auth_cookies(client, persona["cookies"])
    return await client.post(SHARES, json={"theme": "light"} | cuerpo)


def _referencia(respuesta) -> str:
    return respuesta.json()["url"].rsplit("/c/", 1)[1]


async def _instantanea(referencia_url: str) -> dict:
    """La instantánea guardada del último compartido con esa imagen (por su huella no: por id)."""
    filas = await sql_en_la_bd_de_test(
        "SELECT snapshot, player_ids FROM shares ORDER BY created_at DESC LIMIT 1"
    )
    fila = filas.one()
    datos = fila.snapshot if isinstance(fila.snapshot, dict) else json.loads(fila.snapshot)
    return {"snapshot": datos, "player_ids": fila.player_ids, "url": referencia_url}


async def _rapida_con_luis(client: AsyncClient) -> dict:
    """Un Stableford terminado de Ana con Luis (amigo, con cuenta) y un invitado, 18 hoyos."""
    admin = await create_admin_user(
        client, f"rev_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Prueba"
    )
    ana = await _persona(client, "Ana")
    luis = await _persona(client, "Luis")
    await _make_friends(client, ana, luis)
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(RAPIDAS, json={"golf_course_id": campo, "scoring_format": "STABLEFORD"})
    ).json()["id"]
    con_luis = await client.post(
        f"{RAPIDAS}/{partida}/participants", json={"friend_user_id": luis["user"]["id"]}
    )
    assert con_luis.status_code == 201, con_luis.text
    invitado = await client.post(
        f"{RAPIDAS}/{partida}/participants/guest",
        json={"first_name": "Pepe", "last_name": "Ruiz", "handicap": 12.0},
    )
    assert invitado.status_code == 201, invitado.text
    participantes = invitado.json()["participants"]
    pepe = next(p for p in participantes if p.get("is_guest"))["participant_id"]
    luis_pid = next(p for p in participantes if p.get("user_id") == luis["user"]["id"])[
        "participant_id"
    ]
    empezada = await client.post(
        f"{RAPIDAS}/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]}
    )
    assert empezada.status_code == 200, empezada.text
    for hoyo in range(1, 19):
        await client.post(f"{RAPIDAS}/{partida}/holes/{hoyo}/score", json={"score": 4})
        for pid, golpes in ((luis_pid, 5), (pepe, 6)):
            anotado = await client.post(
                f"{RAPIDAS}/{partida}/participants/{pid}/holes/{hoyo}/score",
                json={"score": golpes},
            )
            assert anotado.status_code == 200, anotado.text
    terminada = await client.post(f"{RAPIDAS}/{partida}/complete")
    assert terminada.status_code == 200, terminada.text
    return {"ana": ana, "luis": luis, "partida": partida, "pepe": pepe, "luis_pid": luis_pid}


async def test_a18_stroke_play_card_validated_with_the_day_of_its_round(client: AsyncClient):
    """
    Given: una partida de stroke play abierta: un jugador anota su 4 y su marcador le valida
    When: el jugador comparte su tarjeta
    Then: 201; un hoyo jugado con 4 golpes y el día, el de su franja
    """
    from main import app
    from src.config.dependencies import get_reloj_del_servidor

    partida, por_id = await _con_partida(client)
    dia = ahora_utc_sin_zona().date() + timedelta(days=30)
    app.dependency_overrides[get_reloj_del_servidor] = lambda: (
        lambda: datetime(dia.year, dia.month, dia.day, 12, 0, tzinfo=UTC)
    )
    try:
        yo = partida["players"][0]["user_id"]
        marcador = next(p["user_id"] for p in partida["players"] if p["marks_user_id"] == yo)
        propio = await _anotar(
            client, por_id[yo], partida, own_score=4, marked_player_id=_marca_a(partida, yo)
        )
        assert propio.status_code == 200, propio.text
        validado = await _anotar(
            client, por_id[marcador], partida, own_score=5, marked_player_id=yo, marked_score=4
        )
        assert validado.status_code == 200, validado.text

        compartido = await _comparte(
            client,
            por_id[yo],
            kind="SCORECARD",
            scope="STROKE_GROUP",
            target_id=partida["id"],
            subject_id=yo,
        )
    finally:
        app.dependency_overrides.pop(get_reloj_del_servidor, None)

    assert compartido.status_code == 201, compartido.text
    guardado = await _instantanea(compartido.json()["url"])
    hoyos = guardado["snapshot"]["contenido"]["hoyos"]
    assert [h["golpes"] for h in hoyos if h["golpes"] is not None] == [4]
    assert guardado["snapshot"]["dia"] == dia.isoformat()


async def test_a19_c4_uppercase_subject_and_public_reads_of_card_stats_and_quick(
    client: AsyncClient,
):
    """
    Given: una rápida terminada de Ana
    When: comparte la tarjeta del invitado (`subject_id` en mayúsculas), sus estadísticas y la
        clasificación; y se leen ficha e imagen con y sin sesión
    Then: 201 las tres; con sesión, `open_path` de la rápida en tarjeta y clasificación, y las
        suyas (`/stats`) en estadísticas; sin sesión, ninguno; las imágenes, PNG de 1200 x 630
    """
    montaje = await _rapida_con_luis(client)
    ana, partida = montaje["ana"], montaje["partida"]

    tarjeta = await _comparte(
        client,
        ana,
        kind="SCORECARD",
        scope="QUICK_MATCH",
        target_id=partida,
        subject_id=montaje["pepe"].upper(),
    )
    estadisticas = await _comparte(client, ana, kind="STATS", scope="PROFILE")
    clasificacion = await _comparte(
        client, ana, kind="STANDINGS", scope="QUICK_MATCH", target_id=partida
    )
    respuestas = (tarjeta, estadisticas, clasificacion)
    assert [r.status_code for r in respuestas] == [201, 201, 201], [r.text for r in respuestas]
    referencias = [_referencia(r) for r in respuestas]

    con_sesion = [(await client.get(f"{SHARES}/{r}")).json()["open_path"] for r in referencias]
    imagenes = [await client.get(r.json()["image_paths"]["light"]) for r in respuestas]
    client.cookies.clear()
    sin_sesion = [(await client.get(f"{SHARES}/{r}")).json().get("open_path") for r in referencias]

    rapida = f"/quick-matches/{partida}/shared"
    assert con_sesion == [rapida, "/stats", rapida]
    assert sin_sesion == [None, None, None]
    for imagen in imagenes:
        assert imagen.status_code == 200
        assert Image.open(io.BytesIO(imagen.content)).size == (1200, 630)


async def test_g1_a_player_of_a_shared_card_deletes_the_account(client: AsyncClient):
    """
    Given: Ana comparte la tarjeta de Luis y la clasificación de su rápida
    When: Luis borra su cuenta
    Then: en las dos, «Jugador» donde salía Luis, y su cuenta fuera de `player_ids`
    """
    montaje = await _rapida_con_luis(client)
    ana, luis = montaje["ana"], montaje["luis"]
    tarjeta = await _comparte(
        client,
        ana,
        kind="SCORECARD",
        scope="QUICK_MATCH",
        target_id=montaje["partida"],
        subject_id=montaje["luis_pid"],
    )
    tabla = await _comparte(
        client, ana, kind="STANDINGS", scope="QUICK_MATCH", target_id=montaje["partida"]
    )
    assert (tarjeta.status_code, tabla.status_code) == (201, 201), tabla.text

    set_auth_cookies(client, luis["cookies"])
    borrado = await client.post("/api/v1/users/me/delete", json={"password": CLAVE})
    assert borrado.status_code == 200, borrado.text

    filas = (
        await sql_en_la_bd_de_test(
            "SELECT kind, snapshot::text AS texto, player_ids FROM shares WHERE shared_by = :ana",
            ana=ana["user"]["id"],
        )
    ).all()
    assert sorted(f.kind for f in filas) == ["SCORECARD", "STANDINGS"]
    for fila in filas:
        assert "Luis" not in fila.texto and "Jugador" in fila.texto
        assert luis["user"]["id"] not in fila.player_ids


async def test_m2_a_friend_shares_a_quick_match_and_an_outsider_cannot(client: AsyncClient):
    """
    Given: Eva, amiga de Ana sin jugar su rápida; y Raúl, que ni juega ni es amigo
    When: Eva comparte la clasificación y la tarjeta del invitado; Raúl, la clasificación
    Then: Eva 201 con el invitado como «Jugador» y sin HCP; su tarjeta, 404; Raúl, 404
    """
    montaje = await _rapida_con_luis(client)
    eva, raul = await _persona(client, "Eva"), await _persona(client, "Raul")
    await _make_friends(client, eva, montaje["ana"])
    partida = montaje["partida"]

    de_eva = await _comparte(client, eva, kind="STANDINGS", scope="QUICK_MATCH", target_id=partida)
    guardado = await _instantanea(de_eva.json()["url"]) if de_eva.status_code == 201 else None
    tarjeta = await _comparte(
        client,
        eva,
        kind="SCORECARD",
        scope="QUICK_MATCH",
        target_id=partida,
        subject_id=montaje["pepe"],
    )
    de_raul = await _comparte(
        client, raul, kind="STANDINGS", scope="QUICK_MATCH", target_id=partida
    )

    assert de_eva.status_code == 201, de_eva.text
    filas = guardado["snapshot"]["contenido"]["filas"]
    assert [(f["nombre"], f["hcp"]) for f in filas if f["nombre"] == "Jugador"] == [
        ("Jugador", None)
    ]
    assert tarjeta.status_code == 404, tarjeta.text
    assert de_raul.status_code == 404, de_raul.text


async def test_m2_player_not_sharing_activity(client: AsyncClient):
    """
    Given: Luis apaga compartir su actividad
    When: Ana comparte la clasificación y la tarjeta de Luis; Luis, su propia tarjeta
    Then: en la de Ana, Luis es «Jugador» sin HCP; su tarjeta, a Ana 404; a él, 201
    """
    montaje = await _rapida_con_luis(client)
    ana, luis, partida = montaje["ana"], montaje["luis"], montaje["partida"]
    set_auth_cookies(client, luis["cookies"])
    apagado = await client.put("/api/v1/social/activity-sharing", json={"enabled": False})
    assert apagado.status_code == 200, apagado.text

    tabla = await _comparte(client, ana, kind="STANDINGS", scope="QUICK_MATCH", target_id=partida)
    guardado = await _instantanea(tabla.json()["url"]) if tabla.status_code == 201 else None
    tarjeta = {
        "kind": "SCORECARD",
        "scope": "QUICK_MATCH",
        "target_id": partida,
        "subject_id": montaje["luis_pid"],
    }
    de_ana = await _comparte(client, ana, **tarjeta)
    suya = await _comparte(client, luis, **tarjeta)

    assert tabla.status_code == 201, tabla.text
    nombres = [(f["nombre"], f["hcp"]) for f in guardado["snapshot"]["contenido"]["filas"]]
    assert ("Jugador", None) in nombres
    assert not any(n.startswith("Luis") for n, _ in nombres)
    assert luis["user"]["id"] not in guardado["player_ids"]
    assert de_ana.status_code == 404, de_ana.text
    assert suya.status_code == 201, suya.text


async def test_a17_ryder_card_with_a_validated_hole(client: AsyncClient):
    """
    Given: un partido de la Ryder en juego: A hace 4 en el 1 y B se lo valida
    When: A comparte su tarjeta
    Then: 201 con el 1 jugado con 4 golpes (la vista de la Ryder valida en minúsculas)
    """
    ctx = await setup_match_in_progress(client)
    a, b = ctx["player_a"], ctx["player_b"]
    partido = f"/api/v1/competitions/matches/{ctx['match_id']}/scores/holes/1"
    set_auth_cookies(client, a["cookies"])
    await client.post(
        partido, json={"own_score": 4, "marked_player_id": b["user"]["id"], "marked_score": 5}
    )
    set_auth_cookies(client, b["cookies"])
    validado = await client.post(
        partido, json={"own_score": 5, "marked_player_id": a["user"]["id"], "marked_score": 4}
    )
    assert validado.status_code == 200, validado.text

    compartido = await _comparte(
        client,
        a,
        kind="SCORECARD",
        scope="RYDER_MATCH",
        target_id=ctx["match_id"],
        subject_id=a["user"]["id"],
    )

    assert compartido.status_code == 201, compartido.text
    hoyos = (await _instantanea(compartido.json()["url"]))["snapshot"]["contenido"]["hoyos"]
    assert [h["golpes"] for h in hoyos if h["golpes"] is not None] == [4]
