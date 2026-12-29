"""
Las partidas de stroke play que nadie termina se cierran solas, contra Postgres
de verdad (28 dic 2026): la consulta de las franjas sin acabar, el cierre con su
sesión propia y el candado entre procesos.

| Caso                                              | Qué pasa                                   |
|---------------------------------------------------|--------------------------------------------|
| Pasado el plazo, una vuelta                       | completa: entregada; a medias: retirado;   |
|                                                   | sin golpes: no presentado; partida acabada |
| Y después el organizador                          | completa la competición                    |
| Antes del plazo                                   | no se toca                                 |
| Otro proceso con el candado                       | no hace la vuelta                          |
| La segunda vuelta                                 | ya no hay nada que cerrar                  |
| Las candidatas                                    | jornada ya llegada y competición en juego  |
"""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config.cierre_de_franjas import CANDADO_DEL_CIERRE_DE_FRANJAS, CierreDeFranjas
from src.modules.competition.application.use_cases.cerrar_franjas_pasadas_de_plazo_use_case import (
    ClosedTeeWindows,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.partida_repository import (
    SQLAlchemyPartidaRepository,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.conftest import _URL_DE_LA_BD_DE_TEST, set_auth_cookies
from tests.integration.api.v1.test_tee_group_scoring_endpoints import (
    _stableford,
    _ya_abrio,  # noqa: F401
)
from tests.integration.api.v1.test_tee_groups_endpoints import _generar

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

# El torneo de prueba se juega dentro de 30 días. Su plazo es la medianoche de
# dos días después a la hora del campo: en UTC, entre las 10:00 del día siguiente
# y las 12:00 del otro, según la zona
JORNADA = ahora_utc_sin_zona().date() + timedelta(days=30)
ANTES_EN_CUALQUIER_ZONA = datetime(JORNADA.year, JORNADA.month, JORNADA.day, tzinfo=UTC) + (
    timedelta(days=1)
)
DESPUES_EN_CUALQUIER_ZONA = ANTES_EN_CUALQUIER_ZONA + timedelta(days=2)


async def _vuelta(reloj: datetime, bloqueada: bool = False) -> ClosedTeeWindows | None:
    """Una vuelta del cierre, contra la base de datos de este test."""
    motor = create_async_engine(_URL_DE_LA_BD_DE_TEST["url"])
    try:
        fabrica = async_sessionmaker(bind=motor, expire_on_commit=False)
        if not bloqueada:
            return await CierreDeFranjas(fabrica, reloj=lambda: reloj).vuelta()
        async with motor.connect() as otro_proceso:
            await otro_proceso.scalar(
                text("SELECT pg_advisory_lock(:k)"), {"k": CANDADO_DEL_CIERRE_DE_FRANJAS}
            )
            try:
                return await CierreDeFranjas(fabrica, reloj=lambda: reloj).vuelta()
            finally:
                await otro_proceso.scalar(
                    text("SELECT pg_advisory_unlock(:k)"), {"k": CANDADO_DEL_CIERRE_DE_FRANJAS}
                )
    finally:
        await motor.dispose()


async def _validar(client, partida, jugador, hoyos):
    """El organizador mete los dos lados: el hoyo queda validado."""
    for hoyo in hoyos:
        respuesta = await client.put(
            f"/api/v1/competitions/groups/{partida['id']}/players/{jugador}/holes/{hoyo}",
            json={"own_score": 5, "marker_score": 5},
        )
        assert respuesta.status_code == 200, respuesta.text


async def _vista(client, partida):
    respuesta = await client.get(f"/api/v1/competitions/groups/{partida['id']}/scoring-view")
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


async def _jugada(client):
    """
    Una partida de cuatro, sin entregar nadie: uno completo, uno a medias y dos
    sin nada. El organizador juega en ella y es quien mete los golpes: corregir a
    quien él marca le deja como «ha jugado», así que el completo es él mismo y el
    de a medias, uno al que no marca; los otros dos no tocan nada.
    """
    organizador, competicion, franja, _ = await _stableford(client)
    generadas = await _generar(client, organizador, franja)
    assert generadas.status_code == 200, generadas.text
    (partida,) = generadas.json()["groups"]
    completo = organizador["user"]["id"]
    marca_a = {p["user_id"]: p["marks_user_id"] for p in partida["players"]}
    a_medias = marca_a[marca_a[completo]]
    sin_nada = [u for u in marca_a if u not in (completo, a_medias)]
    assert len(sin_nada) == 2
    set_auth_cookies(client, organizador["cookies"])
    await _validar(client, partida, completo, range(1, 19))
    await _validar(client, partida, a_medias, range(1, 10))
    return organizador, competicion, franja, partida, completo, a_medias, sin_nada


@pytest.mark.usefixtures("_ya_abrio")
async def test_a_pass_after_the_deadline_closes_what_nobody_finished(client: AsyncClient):
    organizador, competicion, _, partida, completo, a_medias, sin_nada = await _jugada(client)
    antes = await _vista(client, partida)
    assert antes["status"] == "IN_PROGRESS"
    assert {p["card_status"] for p in antes["players"]} == {"JUGANDO"}

    resumen = await _vuelta(DESPUES_EN_CUALQUIER_ZONA)

    assert resumen == ClosedTeeWindows(windows=1, groups=1, failed=0)
    set_auth_cookies(client, organizador["cookies"])
    vista = await _vista(client, partida)
    assert vista["status"] == "COMPLETED"
    tarjetas = {p["user_id"]: p["card_status"] for p in vista["players"]}
    assert tarjetas == {
        completo: "ENTREGADA",
        a_medias: "RETIRADO",
        **dict.fromkeys(sin_nada, "NO_PRESENTADO"),
    }

    # Y ya se puede completar: lo que no dejaba el torneo de La Toja
    completada = await client.post(f"/api/v1/competitions/{competicion['id']}/complete")
    assert completada.status_code == 200, completada.text
    assert completada.json()["status"] == "COMPLETED"

    # La segunda vuelta no tiene nada que cerrar
    assert await _vuelta(DESPUES_EN_CUALQUIER_ZONA + timedelta(hours=1)) == ClosedTeeWindows()


@pytest.mark.usefixtures("_ya_abrio")
async def test_before_the_deadline_nothing_is_touched(client: AsyncClient):
    organizador, _, _, partida, *_ = await _jugada(client)

    resumen = await _vuelta(ANTES_EN_CUALQUIER_ZONA)

    assert resumen == ClosedTeeWindows()
    set_auth_cookies(client, organizador["cookies"])
    vista = await _vista(client, partida)
    assert vista["status"] == "IN_PROGRESS"
    assert {p["card_status"] for p in vista["players"]} == {"JUGANDO"}


@pytest.mark.usefixtures("_ya_abrio")
async def test_with_the_lock_taken_the_pass_is_skipped(client: AsyncClient):
    organizador, _, _, partida, *_ = await _jugada(client)

    resultado = await _vuelta(DESPUES_EN_CUALQUIER_ZONA, bloqueada=True)

    assert resultado is None
    set_auth_cookies(client, organizador["cookies"])
    assert (await _vista(client, partida))["status"] == "IN_PROGRESS"


async def _candidatas(hasta) -> list[str]:
    motor = create_async_engine(_URL_DE_LA_BD_DE_TEST["url"])
    try:
        async with async_sessionmaker(bind=motor, expire_on_commit=False)() as sesion:
            franjas = await SQLAlchemyPartidaRepository(sesion).franjas_sin_acabar(hasta)
            return [str(f.value) for f in franjas]
    finally:
        await motor.dispose()


@pytest.mark.usefixtures("_ya_abrio")
async def test_the_candidates_in_postgres(client: AsyncClient):
    organizador, competicion, franja, *_ = await _jugada(client)

    # Con la jornada ese día o antes, una vez aunque tenga varias partidas
    assert await _candidatas(JORNADA) == [str(franja)]
    assert await _candidatas(JORNADA + timedelta(days=5)) == [str(franja)]
    # Una jornada que aún no ha llegado no se lee
    assert await _candidatas(JORNADA - timedelta(days=1)) == []

    # Y cancelada, tampoco: no vuelve cada hora para nada
    set_auth_cookies(client, organizador["cookies"])
    cancelada = await client.post(f"/api/v1/competitions/{competicion['id']}/cancel")
    assert cancelada.status_code == 200, cancelada.text
    assert await _candidatas(JORNADA) == []
    assert await _vuelta(DESPUES_EN_CUALQUIER_ZONA) == ClosedTeeWindows()
