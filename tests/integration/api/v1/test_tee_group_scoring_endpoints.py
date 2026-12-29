"""
Anotar en las partidas de stroke play por la API (#251, PR 5).

| Caso                                        | Respuesta                                  |
|---------------------------------------------|--------------------------------------------|
| Antes de la primera salida                  | 409 SCORING_NOT_OPEN_YET + scoring_opens_at|
| Su golpe y el de su marcado                 | 200 con la vista                           |
| Marcando a otro                             | 403 NOT_YOUR_MARKED_PLAYER                 |
| Quien no juega la partida                   | 403 NOT_GROUP_PLAYER                       |
| Hoyo 19                                     | 400 INVALID_HOLE                           |
| Levantar bola en Medal                      | 400 PICKED_UP_NOT_ALLOWED                  |
| Sin ningún golpe                            | 422, la partida sin empezar                |
| Con acting_as                               | 422                                        |
| La vista, de una que no existe              | 200 / 404                                  |
"""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from httpx import AsyncClient

from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.conftest import set_auth_cookies
from tests.integration.api.v1.test_tee_groups_endpoints import (
    _generar,
    _stableford as _stableford_con_el_reloj,
    _usuario,
)

pytestmark = pytest.mark.asyncio


async def _stableford(*args, **kwargs):
    """
    El torneo se monta con el reloj de verdad: con el de `_ya_abrio` (mediodía
    del día del torneo) su franja de las 9 nacería ya pasada, y no se puede
    crear (QA del 11 oct 2026). El reloj falso vuelve para anotar.
    """
    from main import app
    from src.config.dependencies import get_reloj_del_servidor

    falso = app.dependency_overrides.pop(get_reloj_del_servidor, None)
    try:
        return await _stableford_con_el_reloj(*args, **kwargs)
    finally:
        if falso is not None:
            app.dependency_overrides[get_reloj_del_servidor] = falso


@pytest.fixture
def _ya_abrio():
    """El reloj del servidor, a mediodía del día del torneo (la franja sale a las 9)."""
    from main import app
    from src.config.dependencies import get_reloj_del_servidor

    dia = ahora_utc_sin_zona().date() + timedelta(days=30)
    app.dependency_overrides[get_reloj_del_servidor] = lambda: (
        lambda: datetime(dia.year, dia.month, dia.day, 12, 0, tzinfo=UTC)
    )
    yield
    app.dependency_overrides.pop(get_reloj_del_servidor, None)


async def _con_partida(client: AsyncClient, tipo: str = "STABLEFORD"):
    organizador, _, franja, otros = await _stableford(client, tipo=tipo)
    generadas = await _generar(client, organizador, franja)
    assert generadas.status_code == 200, generadas.text
    (partida,) = generadas.json()["groups"]
    por_id = {o["user"]["id"]: o for o in [organizador, *otros]}
    return partida, por_id


async def _anotar(client, quien, partida, hoyo=1, **body):
    set_auth_cookies(client, quien["cookies"])
    return await client.post(
        f"/api/v1/competitions/groups/{partida['id']}/scores/holes/{hoyo}", json=body
    )


def _marca_a(partida, user_id):
    return next(p["marks_user_id"] for p in partida["players"] if p["user_id"] == user_id)


async def test_before_the_first_tee_time(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]

    respuesta = await _anotar(
        client, por_id[yo], partida, own_score=4, marked_player_id=_marca_a(partida, yo)
    )

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["error_code"] == "SCORING_NOT_OPEN_YET"
    assert respuesta.json()["scoring_opens_at"]


@pytest.mark.usefixtures("_ya_abrio")
async def test_own_and_marked_score(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]
    marcado = _marca_a(partida, yo)

    respuesta = await _anotar(
        client, por_id[yo], partida, own_score=4, marked_player_id=marcado, marked_score=5
    )

    assert respuesta.status_code == 200, respuesta.text
    vista = respuesta.json()
    assert vista["status"] == "IN_PROGRESS"
    assert vista["i_mark_user_id"] == marcado
    jugadores = {p["user_id"]: p for p in vista["players"]}
    assert jugadores[yo]["holes"][0]["own_score"] == 4
    assert jugadores[marcado]["holes"][0]["marker_score"] == 5


@pytest.mark.usefixtures("_ya_abrio")
async def test_own_score_without_marked_player(client: AsyncClient):
    """
    Given una partida de stroke play / When el jugador manda solo su golpe, sin
    marcado / Then se guarda. El DTO es el de la Ryder, donde `marked_player_id`
    pasó a ser opcional (25 oct 2026): aquí ya se ignoraba sin `marked_score`.
    """
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]

    respuesta = await _anotar(client, por_id[yo], partida, own_score=4)

    assert respuesta.status_code == 200, respuesta.text
    jugadores = {p["user_id"]: p for p in respuesta.json()["players"]}
    assert jugadores[yo]["holes"][0]["own_score"] == 4


@pytest.mark.usefixtures("_ya_abrio")
async def test_without_any_stroke(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]

    respuesta = await _anotar(client, por_id[yo], partida, marked_player_id=_marca_a(partida, yo))

    assert respuesta.status_code == 422, respuesta.text
    vista = await client.get(f"/api/v1/competitions/groups/{partida['id']}/scoring-view")
    assert vista.json()["status"] == "SCHEDULED"


@pytest.mark.usefixtures("_ya_abrio")
async def test_acting_as(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]

    respuesta = await _anotar(
        client,
        por_id[yo],
        partida,
        own_score=4,
        marked_player_id=_marca_a(partida, yo),
        acting_as=yo,
    )

    assert respuesta.status_code == 422, respuesta.text


@pytest.mark.usefixtures("_ya_abrio")
async def test_marking_someone_else(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]
    otro = next(
        p["user_id"] for p in partida["players"] if p["user_id"] not in (yo, _marca_a(partida, yo))
    )

    respuesta = await _anotar(
        client, por_id[yo], partida, own_score=4, marked_player_id=otro, marked_score=5
    )

    assert respuesta.status_code == 403, respuesta.text
    assert respuesta.json()["error_code"] == "NOT_YOUR_MARKED_PLAYER"


@pytest.mark.usefixtures("_ya_abrio")
async def test_someone_not_in_the_group(client: AsyncClient):
    partida, _ = await _con_partida(client)
    ajeno = await _usuario(client)

    respuesta = await _anotar(
        client, ajeno, partida, own_score=4, marked_player_id=ajeno["user"]["id"]
    )

    assert respuesta.status_code == 403, respuesta.text
    assert respuesta.json()["error_code"] == "NOT_GROUP_PLAYER"


@pytest.mark.usefixtures("_ya_abrio")
async def test_hole_nineteen(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]

    respuesta = await _anotar(
        client, por_id[yo], partida, hoyo=19, own_score=4, marked_player_id=_marca_a(partida, yo)
    )

    assert respuesta.status_code == 400, respuesta.text
    assert respuesta.json()["error_code"] == "INVALID_HOLE"


@pytest.mark.usefixtures("_ya_abrio")
async def test_picking_up_in_medal(client: AsyncClient):
    partida, por_id = await _con_partida(client, tipo="MEDAL")
    yo = partida["players"][0]["user_id"]

    respuesta = await _anotar(
        client, por_id[yo], partida, own_score=None, marked_player_id=_marca_a(partida, yo)
    )

    assert respuesta.status_code == 400, respuesta.text
    assert respuesta.json()["error_code"] == "PICKED_UP_NOT_ALLOWED"


async def test_the_view(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]
    set_auth_cookies(client, por_id[yo]["cookies"])

    vista = await client.get(f"/api/v1/competitions/groups/{partida['id']}/scoring-view")
    no_existe = await client.get(f"/api/v1/competitions/groups/{uuid.uuid4()}/scoring-view")

    assert vista.status_code == 200, vista.text
    assert len(vista.json()["players"]) == 4
    assert no_existe.status_code == 404, no_existe.text
    # El campo de su franja, para pedir su mapa de hoyos (BE #532)
    assert vista.json()["golf_course_id"] == await _campo_de_la_franja(vista.json()["round_id"])
    # Y su nombre, bajo el título de la anotación (BE #532, 16 oct)
    assert vista.json()["golf_course_name"] == await _nombre_del_campo(
        vista.json()["golf_course_id"]
    )
    # Y su país (el de prueba es de España): el mapa solo tiene imagen ahí (19 oct)
    assert vista.json()["golf_course_country_code"] == "ES"
    # Sin metros en las barras del campo de prueba, el campo viaja en null
    hoyos = [h for p in vista.json()["players"] for h in p["holes"]]
    assert len(hoyos) == 4 * 18
    assert all("meters" in h and h["meters"] is None for h in hoyos)
    # El hándicap de cada hoyo, desde la barra de cada uno, para la tarjeta (22 dic):
    # los 18 de su barra, cada uno una vez
    for jugador in vista.json()["players"]:
        assert sorted(h["stroke_index"] for h in jugador["holes"]) == list(range(1, 19))


async def test_the_view_carries_the_meters_of_each_tee(client: AsyncClient):
    # Los metros de cada hoyo desde su barra, para el mapa (BE #532, 16 oct)
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]
    set_auth_cookies(client, por_id[yo]["cookies"])
    vista = await client.get(f"/api/v1/competitions/groups/{partida['id']}/scoring-view")
    await _poner_metros(vista.json()["golf_course_id"])

    vista = await client.get(f"/api/v1/competitions/groups/{partida['id']}/scoring-view")

    assert vista.status_code == 200, vista.text
    for jugador in vista.json()["players"]:
        assert [h["meters"] for h in jugador["holes"]] == [300 + n for n in range(1, 19)]


async def _poner_metros(golf_course_id: str) -> None:
    """300 + el número del hoyo, en cada barra del campo."""
    from sqlalchemy import text

    from main import app
    from src.config.dependencies import get_db_session

    async for session in app.dependency_overrides[get_db_session]():
        try:
            await session.execute(
                text(
                    "UPDATE golf_course_tee_holes SET meters = 300 + hole_number WHERE tee_id IN "
                    "(SELECT id FROM golf_course_tees WHERE golf_course_id = :id)"
                ),
                {"id": golf_course_id},
            )
            await session.commit()
            return
        finally:
            await session.close()
    raise AssertionError("sin sesión de BD")


async def _nombre_del_campo(golf_course_id: str) -> str:
    from sqlalchemy import text

    from main import app
    from src.config.dependencies import get_db_session

    async for session in app.dependency_overrides[get_db_session]():
        try:
            fila = await session.execute(
                text("SELECT name FROM golf_courses WHERE id = :id"), {"id": golf_course_id}
            )
            return fila.scalar_one()
        finally:
            await session.close()
    raise AssertionError("sin sesión de BD")


async def _campo_de_la_franja(round_id: str) -> str:
    from sqlalchemy import text

    from main import app
    from src.config.dependencies import get_db_session

    async for session in app.dependency_overrides[get_db_session]():
        try:
            fila = await session.execute(
                text("SELECT golf_course_id FROM rounds WHERE id = :id"), {"id": round_id}
            )
            return str(fila.scalar_one())
        finally:
            await session.close()
    raise AssertionError("sin sesión de BD")


# | Entregar / retirarse                        | Respuesta                                  |
# |---------------------------------------------|--------------------------------------------|
# | Sin empezar                                 | 409 GROUP_NOT_STARTED                      |
# | Con hoyos sin validar                       | 400 SCORECARD_NOT_READY con `holes`        |
# | Retirarse                                   | 200, su tarjeta RETIRADO                   |


async def _post(client, quien, partida, ruta):
    set_auth_cookies(client, quien["cookies"])
    return await client.post(f"/api/v1/competitions/groups/{partida['id']}/scorecard{ruta}")


async def test_delivering_before_the_group_started(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]

    respuesta = await _post(client, por_id[yo], partida, "")

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["error_code"] == "GROUP_NOT_STARTED"


@pytest.mark.usefixtures("_ya_abrio")
async def test_delivering_with_holes_not_validated(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]
    await _anotar(client, por_id[yo], partida, own_score=4, marked_player_id=_marca_a(partida, yo))

    respuesta = await _post(client, por_id[yo], partida, "")

    assert respuesta.status_code == 400, respuesta.text
    assert respuesta.json()["error_code"] == "SCORECARD_NOT_READY"
    assert respuesta.json()["holes"] == list(range(1, 19))


@pytest.mark.usefixtures("_ya_abrio")
async def test_retiring(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]
    await _anotar(client, por_id[yo], partida, own_score=4, marked_player_id=_marca_a(partida, yo))

    respuesta = await _post(client, por_id[yo], partida, "/retire")

    assert respuesta.status_code == 200, respuesta.text
    jugadores = {p["user_id"]: p for p in respuesta.json()["players"]}
    assert jugadores[yo]["card_status"] == "RETIRADO"


# | Organizador                                  | Respuesta                                  |
# |----------------------------------------------|--------------------------------------------|
# | Corrige los dos lados de un hoyo             | 200, validado                              |
# | Un jugador intenta corregir                  | 403 NOT_ORGANIZER                          |
# | Corrige sin ningún lado                      | 422                                        |
# | No presentado, y reabrir                     | 200, NO_PRESENTADO / JUGANDO               |
# | No presentado antes de la 1.ª salida         | 409 SCORING_NOT_OPEN_YET                   |
# | Cierra la franja                             | 200, las partidas acabadas                 |


async def _con_partida_y_organizador(client):
    organizador, _, franja, otros = await _stableford(client)
    generadas = await _generar(client, organizador, franja)
    (partida,) = generadas.json()["groups"]
    por_id = {o["user"]["id"]: o for o in [organizador, *otros]}
    return organizador, franja, partida, por_id


@pytest.mark.usefixtures("_ya_abrio")
async def test_the_organiser_corrects_both_sides(client: AsyncClient):
    organizador, _, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])

    respuesta = await client.put(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/holes/3",
        json={"own_score": 5, "marker_score": 5},
    )

    assert respuesta.status_code == 200, respuesta.text
    suyo = next(p for p in respuesta.json()["players"] if p["user_id"] == jugador)
    assert suyo["holes"][2]["status"] == "MATCH"


@pytest.mark.usefixtures("_ya_abrio")
async def test_a_player_cannot_correct(client: AsyncClient):
    _, _, partida, por_id = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, por_id[jugador]["cookies"])

    respuesta = await client.put(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/holes/3",
        json={"own_score": 5, "marker_score": 5},
    )

    assert respuesta.status_code == 403, respuesta.text
    assert respuesta.json()["error_code"] == "NOT_ORGANIZER"


@pytest.mark.usefixtures("_ya_abrio")
async def test_a_correction_without_any_side(client: AsyncClient):
    organizador, _, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])

    respuesta = await client.put(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/holes/3", json={}
    )

    assert respuesta.status_code == 422, respuesta.text


@pytest.mark.usefixtures("_ya_abrio")
async def test_no_show_and_reopen(client: AsyncClient):
    organizador, _, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])
    base = f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}"

    no_presentado = await client.post(f"{base}/no-show")
    reabierta = await client.post(f"{base}/reopen")

    def tarjeta(respuesta):
        return next(p for p in respuesta.json()["players"] if p["user_id"] == jugador)[
            "card_status"
        ]

    assert no_presentado.status_code == 200, no_presentado.text
    assert tarjeta(no_presentado) == "NO_PRESENTADO"
    assert reabierta.status_code == 200, reabierta.text
    assert tarjeta(reabierta) == "JUGANDO"


@pytest.mark.usefixtures("_ya_abrio")
async def test_reopening_an_open_card(client: AsyncClient):
    organizador, _, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])

    respuesta = await client.post(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/reopen"
    )

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["error_code"] == "SCORECARD_ALREADY_OPEN"


@pytest.mark.usefixtures("_ya_abrio")
async def test_a_player_with_strokes_is_retired_not_a_no_show(client: AsyncClient):
    organizador, _, partida, por_id = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    anotado = await _anotar(
        client,
        por_id[jugador],
        partida,
        own_score=4,
        marked_player_id=_marca_a(partida, jugador),
        marked_score=4,
    )
    assert anotado.status_code == 200, anotado.text
    set_auth_cookies(client, organizador["cookies"])
    base = f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}"

    no_presentado = await client.post(f"{base}/no-show")
    retirado = await client.post(f"{base}/retire")

    assert no_presentado.status_code == 409, no_presentado.text
    assert no_presentado.json()["error_code"] == "PLAYER_HAS_STROKES"
    assert retirado.status_code == 200, retirado.text
    suyo = next(p for p in retirado.json()["players"] if p["user_id"] == jugador)
    assert suyo["card_status"] == "RETIRADO"


@pytest.mark.usefixtures("_ya_abrio")
async def test_who_only_scored_whom_they_mark_played_even_after_a_correction(
    client: AsyncClient,
):
    # Lo guardado en la BD dice quién anotó como marcador (13 oct 2026)
    organizador, _, partida, por_id = await _con_partida_y_organizador(client)
    marcador = partida["players"][1]["user_id"]
    marcado = _marca_a(partida, marcador)
    anotado = await _anotar(
        client, por_id[marcador], partida, marked_player_id=marcado, marked_score=4
    )
    assert anotado.status_code == 200, anotado.text
    set_auth_cookies(client, organizador["cookies"])
    corregido = await client.put(
        f"/api/v1/competitions/groups/{partida['id']}/players/{marcado}/holes/1",
        json={"marker_score": 5},
    )
    assert corregido.status_code == 200, corregido.text

    respuesta = await client.post(
        f"/api/v1/competitions/groups/{partida['id']}/players/{marcador}/no-show"
    )

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["error_code"] == "PLAYER_HAS_STROKES"


@pytest.mark.usefixtures("_ya_abrio")
async def test_deleting_a_mistaken_stroke_then_no_show(client: AsyncClient):
    # El caso de Agustín (13 oct 2026): el organizador pone un golpe por error a
    # quien no vino, lo borra y ya puede marcarle no presentado
    organizador, _, partida, _ = await _con_partida_y_organizador(client)
    ausente = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])
    base = f"/api/v1/competitions/groups/{partida['id']}/players/{ausente}"
    await client.put(f"{base}/holes/1", json={"own_score": 4, "marker_score": 4})

    antes = await client.post(f"{base}/no-show")
    borrado = await client.delete(f"{base}/holes/1", params={"side": "both"})
    despues = await client.post(f"{base}/no-show")

    assert antes.status_code == 409, antes.text
    assert borrado.status_code == 200, borrado.text
    suyo = next(p for p in borrado.json()["players"] if p["user_id"] == ausente)
    assert suyo["holes"][0]["own_score"] is None
    assert suyo["holes"][0]["marker_score"] is None
    assert despues.status_code == 200, despues.text


@pytest.mark.usefixtures("_ya_abrio")
async def test_a_player_cannot_delete_and_the_side_is_checked(client: AsyncClient):
    organizador, _, partida, por_id = await _con_partida_y_organizador(client)
    jugador, otro = partida["players"][1]["user_id"], partida["players"][2]["user_id"]
    ruta = f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/holes/1"
    set_auth_cookies(client, por_id[otro]["cookies"])
    de_un_jugador = await client.delete(ruta, params={"side": "own"})
    set_auth_cookies(client, organizador["cookies"])
    lado_raro = await client.delete(ruta, params={"side": "all"})

    assert de_un_jugador.status_code == 403, de_un_jugador.text
    assert lado_raro.status_code == 422, lado_raro.text


@pytest.mark.usefixtures("_ya_abrio")
async def test_deleting_a_hole_with_nothing_a_bad_hole_and_a_closed_card(client: AsyncClient):
    organizador, _, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])
    base = f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}"

    vacio = await client.delete(f"{base}/holes/7", params={"side": "both"})
    hoyo_19 = await client.delete(f"{base}/holes/19", params={"side": "both"})
    await client.put(f"{base}/holes/1", json={"own_score": 4})
    await client.post(f"{base}/retire")
    cerrada = await client.delete(f"{base}/holes/1", params={"side": "own"})

    assert vacio.status_code == 200, vacio.text
    assert hoyo_19.status_code == 400, hoyo_19.text
    assert cerrada.status_code == 409, cerrada.text
    assert cerrada.json()["error_code"] == "SCORECARD_ALREADY_SUBMITTED"


@pytest.mark.usefixtures("_ya_abrio")
async def test_a_player_cannot_retire_another(client: AsyncClient):
    _, _, partida, por_id = await _con_partida_y_organizador(client)
    jugador, otro = partida["players"][1]["user_id"], partida["players"][2]["user_id"]
    anotado = await _anotar(
        client,
        por_id[jugador],
        partida,
        own_score=4,
        marked_player_id=_marca_a(partida, jugador),
        marked_score=4,
    )
    assert anotado.status_code == 200, anotado.text
    set_auth_cookies(client, por_id[otro]["cookies"])

    respuesta = await client.post(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/retire"
    )

    assert respuesta.status_code == 403, respuesta.text
    assert respuesta.json()["error_code"] == "NOT_ORGANIZER"


@pytest.mark.usefixtures("_ya_abrio")
async def test_retiring_in_a_group_not_started(client: AsyncClient):
    organizador, _, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])

    respuesta = await client.post(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/retire"
    )

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["error_code"] == "GROUP_NOT_STARTED"


async def test_no_show_before_the_first_tee_time(client: AsyncClient):
    organizador, _, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])

    respuesta = await client.post(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/no-show"
    )

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["error_code"] == "SCORING_NOT_OPEN_YET"


@pytest.mark.usefixtures("_ya_abrio")
async def test_closing_the_window(client: AsyncClient):
    organizador, franja, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])
    await client.put(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/holes/1",
        json={"own_score": 5, "marker_score": 5},
    )

    respuesta = await client.post(f"/api/v1/competitions/rounds/{franja}/groups/close")

    assert respuesta.status_code == 200, respuesta.text
    assert [g["status"] for g in respuesta.json()["groups"]] == ["COMPLETED"]


# | Clasificaciones                              | Respuesta                                  |
# |----------------------------------------------|--------------------------------------------|
# | Franja, con un hoyo validado                 | 200, ese jugador 1.º                       |
# | General / scratch                            | 200, con la regla; scratch con `me`        |
# | Una Ryder                                    | 400 NOT_STROKE_PLAY                        |


@pytest.mark.usefixtures("_ya_abrio")
async def test_the_window_standings(client: AsyncClient):
    organizador, franja, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    set_auth_cookies(client, organizador["cookies"])
    await client.put(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/holes/1",
        json={"own_score": 4, "marker_score": 4},
    )

    respuesta = await client.get(f"/api/v1/competitions/rounds/{franja}/standings")

    assert respuesta.status_code == 200, respuesta.text
    primera = respuesta.json()["rows"][0]
    assert (primera["user_id"], primera["position"], primera["thru"]) == (jugador, 1, 1)
    assert primera["name"]
    # Para «No presentada», «Retirada» (#856)
    assert primera["tee_gender"] == "MALE"
    # De su fila a su tarjeta (29 dic 2026): la partida donde tiene algo anotado
    assert [(t["group_id"], t["round_id"]) for t in primera["played_cards"]] == [
        (partida["id"], franja)
    ]


async def test_overall_and_scratch(client: AsyncClient):
    organizador, competicion, _, _ = await _stableford(client)
    set_auth_cookies(client, organizador["cookies"])

    general = await client.get(f"/api/v1/competitions/{competicion['id']}/standings")
    scratch = await client.get(f"/api/v1/competitions/{competicion['id']}/standings/scratch")

    assert general.status_code == 200, general.text
    assert (general.json()["rule"], general.json()["scale"]) == ("ACCUMULATED", "NETA")
    assert scratch.status_code == 200, scratch.text
    assert scratch.json()["scale"] == "SCRATCH"


async def test_a_ryder_has_no_standings(client: AsyncClient):
    organizador = await _usuario(client)
    start = ahora_utc_sin_zona().date() + timedelta(days=30)
    from tests.conftest import create_competition

    ryder = await create_competition(
        client,
        organizador["cookies"],
        {
            "name": f"Ryder {uuid.uuid4().hex[:8]}",
            "start_date": start.isoformat(),
            "end_date": start.isoformat(),
            "main_country": "ES",
            "play_mode": "HANDICAP",
        },
    )
    set_auth_cookies(client, organizador["cookies"])

    respuesta = await client.get(f"/api/v1/competitions/{ryder['id']}/standings")

    assert respuesta.status_code == 400, respuesta.text
    assert respuesta.json()["error_code"] == "NOT_STROKE_PLAY"


# | El marcador que se va (QA del 11 oct 2026)       | Respuesta                                |
# |--------------------------------------------------|------------------------------------------|
# | Uno se retira                                    | 200, los demás en círculo, él fuera      |
# | Validar lo anotado de quien se quedó solo        | 200, sus hoyos validados                 |
# | Validar lo anotado de quien tiene marcador       | 409 PLAYER_HAS_MARKER                    |
# | No presentado deja a uno solo sin salir          | El último de la siguiente pasa, traído   |


def _de(vista, user_id):
    return next(p for p in vista["players"] if p["user_id"] == user_id)


async def _no_show(client, organizador, partida, user_id):
    set_auth_cookies(client, organizador["cookies"])
    return await client.post(
        f"/api/v1/competitions/groups/{partida['id']}/players/{user_id}/no-show"
    )


@pytest.mark.usefixtures("_ya_abrio")
async def test_who_withdraws_leaves_the_circle(client: AsyncClient):
    partida, por_id = await _con_partida(client)
    yo = partida["players"][0]["user_id"]
    await _anotar(client, por_id[yo], partida, own_score=4, marked_player_id=_marca_a(partida, yo))

    vista = (await _post(client, por_id[yo], partida, "/retire")).json()

    assert _de(vista, yo)["marks_user_id"] is None
    assert _de(vista, yo)["marked_by_user_id"] is None
    quedan = [p for p in vista["players"] if p["user_id"] != yo]
    assert {p["marks_user_id"] for p in quedan} == {p["user_id"] for p in quedan}
    assert all(p["brought_in"] is False for p in vista["players"])


@pytest.mark.usefixtures("_ya_abrio")
async def test_validating_what_the_lone_player_scored(client: AsyncClient):
    organizador, _, partida, por_id = await _con_partida_y_organizador(client)
    *faltan, solo = [p["user_id"] for p in partida["players"]]
    for user_id in faltan:
        assert (await _no_show(client, organizador, partida, user_id)).status_code == 200
    for hoyo, golpes in ((1, 4), (2, 5)):
        anotado = await _anotar(
            client, por_id[solo], partida, hoyo=hoyo, own_score=golpes, marked_player_id=solo
        )
        assert anotado.status_code == 200, anotado.text
    set_auth_cookies(client, organizador["cookies"])

    respuesta = await client.post(
        f"/api/v1/competitions/groups/{partida['id']}/players/{solo}/validate-scored"
    )

    assert respuesta.status_code == 200, respuesta.text
    suyo = _de(respuesta.json(), solo)
    assert suyo["marked_by_user_id"] is None
    assert [h["status"] for h in suyo["holes"][:3]] == ["MATCH", "MATCH", "PENDING"]


@pytest.mark.usefixtures("_ya_abrio")
async def test_validating_someone_with_a_marker(client: AsyncClient):
    organizador, _, partida, _ = await _con_partida_y_organizador(client)
    jugador = partida["players"][0]["user_id"]
    set_auth_cookies(client, organizador["cookies"])

    respuesta = await client.post(
        f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/validate-scored"
    )

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json()["error_code"] == "PLAYER_HAS_MARKER"


async def test_a_no_show_leaving_one_alone_brings_the_last_of_the_next_group(
    client: AsyncClient,
):
    from zoneinfo import ZoneInfo

    from main import app
    from src.config.dependencies import get_reloj_del_servidor

    organizador, competicion, franja, _ = await _stableford(client, jugadores=6)
    generadas = (await _generar(client, organizador, franja)).json()["groups"]
    assert [len(p["players"]) for p in generadas] == [4, 3], generadas
    # La de 3 sale primero: se queda solo uno y la siguiente, de 4, aún no ha salido
    reordenadas = await client.put(
        f"/api/v1/competitions/rounds/{franja}/groups/order",
        json={"group_ids": [generadas[1]["id"], generadas[0]["id"]]},
    )
    assert reordenadas.status_code == 200, reordenadas.text
    primera, segunda = reordenadas.json()["groups"]
    # Un minuto después de la salida de la primera: la segunda aún no ha salido
    dia = date.fromisoformat(competicion["start_date"])
    hora, minuto = map(int, primera["tee_time"].split(":"))
    reloj = datetime(
        dia.year, dia.month, dia.day, hora, minuto, tzinfo=ZoneInfo("Europe/Madrid")
    ) + timedelta(minutes=1)
    app.dependency_overrides[get_reloj_del_servidor] = lambda: lambda: reloj
    try:
        for jugador in primera["players"][:2]:
            respuesta = await _no_show(client, organizador, primera, jugador["user_id"])
            assert respuesta.status_code == 200, respuesta.text
        vista = respuesta.json()
    finally:
        app.dependency_overrides.pop(get_reloj_del_servidor, None)

    viene = segunda["players"][-1]["user_id"]
    queda = primera["players"][2]["user_id"]
    assert _de(vista, viene)["brought_in"] is True
    assert _de(vista, viene)["marks_user_id"] == queda
    assert _de(vista, queda)["marks_user_id"] == viene
    set_auth_cookies(client, organizador["cookies"])
    listado = (await client.get(f"/api/v1/competitions/rounds/{franja}/groups")).json()["groups"]
    assert viene not in [p["user_id"] for p in listado[1]["players"]]
    assert any(p["brought_in"] for p in listado[0]["players"])


@pytest.mark.usefixtures("_ya_abrio")
async def test_a_group_already_out_cannot_be_touched(client: AsyncClient):
    # #544: la que ya salió (aquí, por tener golpes) no se toca
    organizador, franja, partida, por_id = await _con_partida_y_organizador(client)
    jugador = partida["players"][1]["user_id"]
    anotado = await _anotar(
        client,
        por_id[jugador],
        partida,
        own_score=4,
        marked_player_id=_marca_a(partida, jugador),
        marked_score=4,
    )
    assert anotado.status_code == 200, anotado.text
    set_auth_cookies(client, organizador["cookies"])

    vista = await client.get(f"/api/v1/competitions/rounds/{franja}/groups")
    movido = await client.post(
        f"/api/v1/competitions/rounds/{franja}/groups/players",
        json={"user_id": jugador},
    )
    reordenadas = await client.put(
        f"/api/v1/competitions/rounds/{franja}/groups/order",
        json={"group_ids": [partida["id"]]},
    )
    marcadores = await client.put(
        f"/api/v1/competitions/groups/{partida['id']}/markers",
        json={
            "markers": [
                {"user_id": p["user_id"], "marks_user_id": p["marks_user_id"]}
                for p in partida["players"]
            ]
        },
    )

    assert vista.json()["groups"][0]["can_change"] is False
    assert vista.json()["editable"] is False
    assert movido.status_code == 409, movido.text
    assert movido.json()["error_code"] == "GROUP_ALREADY_OUT"
    # Reordenar sin mover la que salió no cambia nada
    assert reordenadas.status_code == 200, reordenadas.text
    assert marcadores.status_code == 409, marcadores.text
    assert marcadores.json()["error_code"] == "GROUP_ALREADY_OUT"
