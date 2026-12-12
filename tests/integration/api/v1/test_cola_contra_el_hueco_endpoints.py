"""
La cola sin cobertura contra un hueco que alguien ocupa antes de vaciarse (2.ª pasada del
Kind, 12 dic 2026; ADR-066): por la API, con la hora de anotar de la cola.

| Caso | Ana manda al id viejo del hueco, ya ocupado por Juan           | Resultado                   |
|------|----------------------------------------------------------------|-----------------------------|
| K1   | el hoyo 1, anotado (en la cola) un minuto antes de ocupar      | 200, de Juan, en su tarjeta |
| K2   | el hoyo 3, sin hora (un envío normal tras ocupar)              | 404 como siempre            |
| K3   | el hoyo 3, con la hora de ahora (anotado tras ocupar)          | 404                         |

| Caso | Juan manda lo suyo, tras liberarle Ana el hueco                | Resultado                   |
|------|----------------------------------------------------------------|-----------------------------|
| K4   | el hoyo 1, anotado (en la cola) antes de liberar               | 200, en el hueco            |
| K5   | el hoyo 3, sin hora, o con la de ahora                         | el rechazo de siempre (403) |
| K6   | `annotated_at` sin zona, o del año 3000                        | 422                         |
| K7   | Ana anotó al hueco los hoyos 1-3 antes de ocuparlo: de la cola, | el 4 entra; el 5, 404       |
|      | el hoyo 4 y el 5                                               |                             |
| K8   | Juan anotó los hoyos 1-3 y Ana le libera: de su cola, el 4 y   | el 4 entra; el 5, 403       |
|      | el 5                                                           |                             |
| K9   | de su cola, a un hoyo del hueco que ya tiene golpe             | 409 HOLE_ALREADY_SCORED     |
"""

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient

from tests.conftest import set_auth_cookies
from tests.integration.api.v1.test_huecos_reservados_endpoints import (
    PARTIDAS,
    _empieza,
    _ocupa,
    _partida_con_hueco,
    _persona,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _manda(client, ana, partida, hueco, hoyo, anotado=None):
    set_auth_cookies(client, ana["cookies"])
    cuerpo = {"score": 5}
    if anotado is not None:
        cuerpo["annotated_at"] = anotado.isoformat()
    return await client.post(
        f"{PARTIDAS}/{partida}/participants/{hueco}/holes/{hoyo}/score", json=cuerpo
    )


async def test_a_queued_score_from_before_the_claim_reaches_the_claimer(client: AsyncClient):
    """K1, K2, K3. Given Juan ocupó el hueco / When Ana vacía su cola / Then solo lo de antes."""
    ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
    partida, hueco, token = await _partida_con_hueco(client, ana)
    await _empieza(client, ana, partida)
    # Entre empezar y ocupar: anotado tras empezar la partida y antes de ocuparlo
    antes = datetime.now(UTC)
    assert (await _ocupa(client, juan, token, hueco)).status_code == 200

    de_antes = await _manda(client, ana, partida, hueco, 1, anotado=antes)
    sin_hora = await _manda(client, ana, partida, hueco, 3)
    de_ahora = await _manda(client, ana, partida, hueco, 3, anotado=datetime.now(UTC))

    assert de_antes.status_code == 200, de_antes.text
    assert de_antes.json()["participant_id"] == juan["user"]["id"]
    assert (sin_hora.status_code, de_ahora.status_code) == (404, 404)
    set_auth_cookies(client, juan["cookies"])
    detalle = (await client.get(f"{PARTIDAS}/{partida}")).json()
    suyos = [
        (h["hole_number"], h["score"])
        for h in detalle["hole_scores"]
        if h["participant_id"] == juan["user"]["id"]
    ]
    assert suyos == [(1, 5)]


async def _lo_suyo(client, juan, partida, hoyo, anotado=None):
    set_auth_cookies(client, juan["cookies"])
    cuerpo = {"score": 6}
    if anotado is not None:
        cuerpo["annotated_at"] = anotado.isoformat()
    return await client.post(f"{PARTIDAS}/{partida}/holes/{hoyo}/score", json=cuerpo)


async def test_a_queued_own_score_from_before_the_release_lands_on_the_slot(client: AsyncClient):
    """K4, K5. Given Ana libera a Juan del hueco / When Juan vacía su cola / Then solo lo de antes."""
    ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
    partida, hueco, token = await _partida_con_hueco(client, ana)
    await _empieza(client, ana, partida)
    assert (await _ocupa(client, juan, token, hueco)).status_code == 200
    antes = datetime.now(UTC)
    set_auth_cookies(client, ana["cookies"])
    liberar = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")
    assert liberar.status_code == 200, liberar.text

    de_antes = await _lo_suyo(client, juan, partida, 1, anotado=antes)
    sin_hora = await _lo_suyo(client, juan, partida, 3)
    de_ahora = await _lo_suyo(client, juan, partida, 3, anotado=datetime.now(UTC))

    assert de_antes.status_code == 200, de_antes.text
    assert de_antes.json()["participant_id"] == hueco
    assert sin_hora.status_code == de_ahora.status_code == 403, (sin_hora.text, de_ahora.text)
    set_auth_cookies(client, ana["cookies"])
    detalle = (await client.get(f"{PARTIDAS}/{partida}")).json()
    del_hueco = [
        (h["hole_number"], h["score"])
        for h in detalle["hole_scores"]
        if h["participant_id"] == hueco
    ]
    assert del_hueco == [(1, 6)]


async def test_a_time_without_zone_is_a_422(client: AsyncClient):
    """K6. Given un `annotated_at` sin zona horaria / Then 422: la cola la manda en UTC con `Z`."""
    ana = await _persona(client, "Ana")
    partida, hueco, _token = await _partida_con_hueco(client, ana)
    await _empieza(client, ana, partida)

    set_auth_cookies(client, ana["cookies"])
    r = await client.post(
        f"{PARTIDAS}/{partida}/participants/{hueco}/holes/1/score",
        json={"score": 5, "annotated_at": "2026-12-12T10:00:00"},
    )
    con_z = await client.post(
        f"{PARTIDAS}/{partida}/participants/{hueco}/holes/1/score",
        json={"score": 5, "annotated_at": "2026-12-12T10:00:00Z"},
    )

    lejos = await client.post(
        f"{PARTIDAS}/{partida}/participants/{hueco}/holes/1/score",
        json={"score": 5, "annotated_at": "3000-01-01T10:00:00Z"},
    )

    assert r.status_code == 422, r.text
    assert lejos.status_code == 422, lejos.text
    assert con_z.status_code == 200, con_z.text


async def test_the_queue_reaches_at_most_one_hole_after_the_last_scored(client: AsyncClient):
    """K7. Given Ana anotó al hueco los hoyos 1-3 y Juan lo ocupa / When llegan el 4 y el 5 / Then 200 y 404."""
    ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
    partida, hueco, token = await _partida_con_hueco(client, ana)
    await _empieza(client, ana, partida)
    for hoyo in (1, 2, 3):
        assert (await _manda(client, ana, partida, hueco, hoyo)).status_code == 200
    antes = datetime.now(UTC)
    assert (await _ocupa(client, juan, token, hueco)).status_code == 200

    cuarto = await _manda(client, ana, partida, hueco, 4, anotado=antes)
    quinto = await _manda(client, ana, partida, hueco, 5, anotado=antes)

    assert cuarto.status_code == 200, cuarto.text
    assert quinto.status_code == 404, quinto.text


async def test_after_a_release_his_queue_reaches_at_most_one_hole_after_the_last(
    client: AsyncClient,
):
    """K8. Given Juan anotó los hoyos 1-3 y Ana le libera / When llegan su 4 y su 5 / Then 200 y 403."""
    ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
    partida, hueco, token = await _partida_con_hueco(client, ana)
    await _empieza(client, ana, partida)
    assert (await _ocupa(client, juan, token, hueco)).status_code == 200
    for hoyo in (1, 2, 3):
        assert (await _lo_suyo(client, juan, partida, hoyo)).status_code == 200
    antes = datetime.now(UTC)
    set_auth_cookies(client, ana["cookies"])
    liberar = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")
    assert liberar.status_code == 200, liberar.text

    cuarto = await _lo_suyo(client, juan, partida, 4, anotado=antes)
    quinto = await _lo_suyo(client, juan, partida, 5, anotado=antes)

    assert cuarto.status_code == 200, cuarto.text
    assert cuarto.json()["participant_id"] == hueco
    assert quinto.status_code == 403, quinto.text


async def test_after_a_release_his_queue_to_a_scored_hole_is_a_clear_409(client: AsyncClient):
    """K9. Given Ana anotó el hoyo 1 del hueco tras liberar a Juan / When llega el de Juan / Then 409."""
    ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
    partida, hueco, token = await _partida_con_hueco(client, ana)
    await _empieza(client, ana, partida)
    assert (await _ocupa(client, juan, token, hueco)).status_code == 200
    antes = datetime.now(UTC)
    set_auth_cookies(client, ana["cookies"])
    liberar = await client.post(f"{PARTIDAS}/{partida}/participants/{juan['user']['id']}/release")
    assert liberar.status_code == 200, liberar.text
    assert (await _manda(client, ana, partida, hueco, 1)).status_code == 200

    r = await _lo_suyo(client, juan, partida, 1, anotado=antes)

    assert r.status_code == 409, r.text
    assert r.json()["error_code"] == "HOLE_ALREADY_SCORED"
    assert "score" not in r.json()
