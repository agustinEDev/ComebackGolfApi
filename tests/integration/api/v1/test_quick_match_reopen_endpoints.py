"""
Reabrir una partida rápida terminada, de punta a punta sobre PostgreSQL (API #146, ADR-065).

| Caso   | Situación                                              | Resultado                          |
|--------|--------------------------------------------------------|------------------------------------|
| R1/A1  | Ana (creadora) reabre la partida terminada con Bea     | 200 en juego; Actividad retira lo  |
|        |                                                        | de las dos; Bea ve «reabierta»     |
| A6/A7  | La cola                                                | ALERT a Bea (actor Ana), BADGE a   |
|        |                                                        | Ana; todo en la transacción        |
| A3/A8  | Ana la termina otra vez                                | Vuelve lo publicado; «reabierta»   |
|        |                                                        | se queda; la ALERT de terminada no |
|        |                                                        | vuelve a sonar a Bea en 24 h       |
| D1     | El detalle de la terminada                             | `can_reopen` solo para Ana         |
| R5     | Bea intenta reabrirla                                  | 403                                |
| R6     | Alguien de fuera                                       | 404                                |
| R4     | Ya está en juego                                       | 409 QUICK_MATCH_NOT_COMPLETED      |
| R2/R3  | Pasados los 7 días, o sin fin guardado                 | 409 REOPEN_WINDOW_CLOSED           |
| R10    | Actividad falla a media transacción                    | 500 y la partida sigue terminada   |
| R12    | Ana intenta cancelar la reabierta                      | 409 REOPENED_QUICK_MATCH_CANNOT_BE_CANCELLED |
| P1/P2  | Reabierta y terminada otra vez entre la lectura y la    | Ninguno de los dos publicadores     |
|        | escritura de cada publicador (sesión real)              | publica lo leído                   |
| A11    | Bea la tiró; Ana la reabre y la termina otra vez       | Nada nuevo para Bea (ni Actividad   |
|        |                                                        | ni alerta)                          |
| N2     | Las partidas en juego de Ana, en SQL                   | Su id, sin cargar entidades         |
| R13    | Cuarta reapertura                                      | 409 REOPEN_LIMIT_REACHED            |
| T1     | Reabierta: tirarla o dejarla fuera de estadísticas     | 409                                |
| S1/S2  | Terminada otra vez, a mano (S1) o sola (S2)            | Su resultado y sus logros vuelven  |
|        |                                                        | a su sitio: la fecha de la primera |
|        |                                                        | publicación (9 dic 2026)           |
| S3     | Terminada otra vez pasadas 24 h de la última alerta,   | Bea recibe la ALERT de terminada:  |
|        | a mano o sola                                          | el aviso suena aunque vuelva a su  |
|        |                                                        | sitio (dentro de 24 h, solo BADGE: |
|        |                                                        | A3/A8)                             |
| S4     | Terminar, reabrir, terminar, reabrir y terminar        | La fecha y lo oculto de la PRIMERA |
|        |                                                        | publicación                        |
"""

from datetime import timedelta

import pytest
from httpx import AsyncClient

from main import app as fastapi_app
from src.config.cierre_de_partidas_rapidas import CierreDePartidasRapidas
from src.config.configuracion_de_push import ConfiguracionDePush
from src.config.dependencies import get_fabrica_de_sesiones
from src.config.settings import Settings
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.ayudas_de_la_cola import hexadecimal
from tests.conftest import (
    create_admin_user,
    create_authenticated_user,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.test_quick_match_endpoints import _create_approved_golf_course

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

PASSWORD = "P@ssw0rd123!"
FEED = "/api/v1/users/me/feed"


@pytest.fixture(autouse=True)
def push_encendido(monkeypatch):
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))


async def _con_token(client: AsyncClient, persona: dict, email: str) -> None:
    set_auth_cookies(client, persona["cookies"])
    r = await client.put(
        "/api/v1/users/me/push-token", json={"platform": "IOS", "token": hexadecimal(email)}
    )
    assert r.status_code == 204, r.text


async def _escena(client: AsyncClient, prefijo: str, antes_de_terminar=None):
    admin = await create_admin_user(client, f"{prefijo}_adm@test.com", PASSWORD, "Admin", "Reabre")
    ana = await create_authenticated_user(
        client, f"{prefijo}_ana@test.com", PASSWORD, "Ana", "Reabre"
    )
    bea = await create_authenticated_user(
        client, f"{prefijo}_bea@test.com", PASSWORD, "Bea", "Reabre"
    )
    await _con_token(client, ana, f"{prefijo}_ana")
    await _con_token(client, bea, f"{prefijo}_bea")
    # Amigas: para añadir a Bea a la partida
    from tests.integration.api.v1.helpers.feed_helper import hacerse_amigos

    await hacerse_amigos(client, ana, bea)
    campo = await _create_approved_golf_course(client, admin, ana)

    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(
            "/api/v1/quick-matches", json={"golf_course_id": campo, "scoring_format": "STABLEFORD"}
        )
    ).json()["id"]
    r = await client.post(
        f"/api/v1/quick-matches/{partida}/participants", json={"friend_user_id": bea["user"]["id"]}
    )
    assert r.status_code == 201, r.text
    r = await client.post(
        f"/api/v1/quick-matches/{partida}/start", json={"scorer_ids": [ana["user"]["id"]]}
    )
    assert r.status_code == 200, r.text
    for hoyo in range(1, 19):
        await client.post(f"/api/v1/quick-matches/{partida}/holes/{hoyo}/score", json={"score": 4})
        r = await client.post(
            f"/api/v1/quick-matches/{partida}/participants/{bea['user']['id']}/holes/{hoyo}/score",
            json={"score": 3 if hoyo == 1 else 5},
        )
        assert r.status_code == 200, r.text
    if antes_de_terminar is not None:
        antes_de_terminar(partida)
    r = await client.post(f"/api/v1/quick-matches/{partida}/complete")
    assert r.status_code == 200, r.text
    return ana, bea, partida


async def _de_la_partida(client: AsyncClient, quien: dict, partida: str) -> list[dict]:
    set_auth_cookies(client, quien["cookies"])
    r = await client.get(FEED)
    assert r.status_code == 200, r.text
    return [e for e in r.json()["events"] if e["source_match_id"] == partida]


async def _reabre(client: AsyncClient, quien: dict, partida: str):
    set_auth_cookies(client, quien["cookies"])
    return await client.post(f"/api/v1/quick-matches/{partida}/reopen")


async def _cola() -> list[tuple]:
    r = await sql_en_la_bd_de_test(
        "select user_id, kind, reason, actor_id, params->>'quick_match_id' "
        "from push_outbox order by kind, user_id"
    )
    return [(f[0].strip(), f[1], f[2], f[3], f[4]) for f in r.fetchall()]


async def test_r1_reopening_withdraws_the_results_and_tells_the_others(client: AsyncClient):
    ana, bea, partida = await _escena(client, "rq1")
    tipos_de_bea = {e["type"] for e in await _de_la_partida(client, bea, partida)}
    assert "QUICK_MATCH_FINISHED" in tipos_de_bea
    birdie_antes = [e for e in await _de_la_partida(client, bea, partida) if e["type"] == "BIRDIE"]
    set_auth_cookies(client, ana["cookies"])
    detalle = (await client.get(f"/api/v1/quick-matches/{partida}")).json()
    assert detalle["can_reopen"] is True
    assert detalle["reopen_until"].endswith("Z")
    set_auth_cookies(client, bea["cookies"])
    assert (await client.get(f"/api/v1/quick-matches/{partida}")).json()["can_reopen"] is False

    r = await _reabre(client, ana, partida)

    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["finished_at"], r.json()["can_reopen"]) == (
        "IN_PROGRESS",
        None,
        False,
    )
    assert await _de_la_partida(client, ana, partida) == []
    (aviso,) = await _de_la_partida(client, bea, partida)
    assert aviso["type"] == "QUICK_MATCH_REOPENED"
    assert aviso["payload"]["player_id"] == ana["user"]["id"]
    assert aviso["payload"]["course_name"]
    id_ana, id_bea = ana["user"]["id"], bea["user"]["id"]
    cola = await _cola()
    reabiertas = [f for f in cola if f[2] == "QUICK_MATCH_REOPENED"]
    assert reabiertas == [(id_bea, "ALERT", "QUICK_MATCH_REOPENED", id_ana, partida)]
    # El número de las dos (uno por usuario esperando: el de antes lo absorbe)
    assert {f[0] for f in cola if f[1] == "BADGE"} == {id_ana, id_bea}

    # A3/A8: terminada otra vez, lo publicado vuelve (el birdie, con su fecha) y el
    # aviso de la reapertura se queda
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(f"/api/v1/quick-matches/{partida}/complete")
    assert r.status_code == 200, r.text
    tipos = {e["type"] for e in await _de_la_partida(client, bea, partida)}
    assert {"QUICK_MATCH_FINISHED", "QUICK_MATCH_REOPENED"} <= tipos
    birdie_despues = [
        e for e in await _de_la_partida(client, bea, partida) if e["type"] == "BIRDIE"
    ]
    assert [e["published_at"] for e in birdie_despues] == [e["published_at"] for e in birdie_antes]
    # Bea ya oyó «terminada» de esta partida hace menos de 24 h: solo el número
    terminadas = [f for f in await _cola() if f[2] == "QUICK_MATCH_FINISHED"]
    assert terminadas == [(id_bea, "ALERT", "QUICK_MATCH_FINISHED", None, partida)]


async def test_r5_r6_r4_who_and_when(client: AsyncClient):
    ana, bea, partida = await _escena(client, "rq2")
    ajeno = await create_authenticated_user(client, "rq2_x@test.com", PASSWORD, "Xavi", "Reabre")

    assert (await _reabre(client, bea, partida)).status_code == 403
    assert (await _reabre(client, ajeno, partida)).status_code == 404
    assert (await _reabre(client, ana, partida)).status_code == 200
    otra_vez = await _reabre(client, ana, partida)
    assert otra_vez.status_code == 409
    assert otra_vez.json()["error_code"] == "QUICK_MATCH_NOT_COMPLETED"

    # R12: una reabierta no se cancela (se termina para devolverla)
    set_auth_cookies(client, ana["cookies"])
    cancelada = await client.post(f"/api/v1/quick-matches/{partida}/cancel")
    assert cancelada.status_code == 409
    assert cancelada.json()["error_code"] == "REOPENED_QUICK_MATCH_CANNOT_BE_CANCELLED"

    # T1: en juego no se tira ni se deja fuera de las estadísticas
    set_auth_cookies(client, bea["cookies"])
    assert (await client.post(f"/api/v1/quick-matches/{partida}/hide")).status_code == 409
    r = await client.post(f"/api/v1/quick-matches/{partida}/stats-exclusion")
    assert r.status_code == 409


@pytest.mark.parametrize("fin", ["timezone('UTC', now()) - interval '7 days 1 minute'", "NULL"])
async def test_r2_r3_the_window_closed(client: AsyncClient, fin: str):
    ana, _, partida = await _escena(client, "rq3" + ("n" if fin == "NULL" else "v"))
    await sql_en_la_bd_de_test(
        f"update quick_matches set finished_at = {fin} where id = :id", id=partida
    )

    r = await _reabre(client, ana, partida)

    assert r.status_code == 409
    assert r.json()["error_code"] == "REOPEN_WINDOW_CLOSED"


async def test_r10_if_activity_fails_nothing_is_reopened(client: AsyncClient, monkeypatch):
    from src.modules.social.application.use_cases import reopen_quick_match_activity_use_case

    ana, bea, partida = await _escena(client, "rq4")

    async def _falla(*_args, **_kwargs):
        await sql_en_la_bd_de_test("select 1")
        raise RuntimeError("Actividad caída")

    monkeypatch.setattr(reopen_quick_match_activity_use_case, "avisa_de_lo_nuevo", _falla)

    assert (await _reabre(client, ana, partida)).status_code == 500

    estado = await sql_en_la_bd_de_test(
        "select status, finished_at is not null from quick_matches where id = :id", id=partida
    )
    assert tuple(estado.one()) == ("COMPLETED", True)
    assert {e["type"] for e in await _de_la_partida(client, bea, partida)} >= {
        "QUICK_MATCH_FINISHED"
    }


async def test_p1_p2_a_stale_read_is_not_published_with_a_real_session(
    client: AsyncClient, monkeypatch
):
    """
    Con la sesión de verdad (la lectura y el candado comparten sesión y objeto): justo
    antes del candado de cada publicador, la partida se «reabre y termina otra vez» en
    otra transacción (su fin cambia). Lo leído ya no vale: no se publica nada de ella.
    """
    from src.modules.quick_match.infrastructure.persistence.sqlalchemy import (
        quick_match_repository,
    )

    clase = quick_match_repository.SQLAlchemyQuickMatchRepository
    original = clase.find_by_id_for_update
    estado = {"armada": False, "llamadas": 0}

    async def con_carrera(self, quick_match_id):
        if estado["armada"]:
            estado["llamadas"] += 1
            # La primera es el candado de «Terminar»; las demás, las de los publicadores
            if estado["llamadas"] > 1:
                await sql_en_la_bd_de_test(
                    "update quick_matches set finished_at = finished_at + interval '1 hour' "
                    "where id = :id",
                    id=str(quick_match_id.value),
                )
        return await original(self, quick_match_id)

    monkeypatch.setattr(clase, "find_by_id_for_update", con_carrera)

    _, bea, partida = await _escena(
        client, "rq5", antes_de_terminar=lambda _p: estado.update(armada=True)
    )

    assert estado["llamadas"] >= 3
    assert await _de_la_partida(client, bea, partida) == []


async def test_a11_who_trashed_it_gets_nothing_when_it_finishes_again(client: AsyncClient):
    ana, bea, partida = await _escena(client, "rq6")
    set_auth_cookies(client, bea["cookies"])
    assert (await client.post(f"/api/v1/quick-matches/{partida}/hide")).status_code == 200
    assert (await _reabre(client, ana, partida)).status_code == 200
    antes = await sql_en_la_bd_de_test(
        "select count(*) from push_outbox where kind = 'ALERT' and user_id = :u",
        u=bea["user"]["id"],
    )
    alertas_antes = antes.scalar_one()

    set_auth_cookies(client, ana["cookies"])
    assert (await client.post(f"/api/v1/quick-matches/{partida}/complete")).status_code == 200

    de_bea = await sql_en_la_bd_de_test(
        "select type from activity_events where user_id = :u and source_match_id = :p",
        u=bea["user"]["id"],
        p=partida,
    )
    # Ni su resultado ni los logros de su tarjeta; su «campo nuevo» sigue en la partida
    # (oculto por la papelera), como desde el 26 nov
    assert set(de_bea.scalars().all()) <= {"NEW_COURSE"}
    despues = await sql_en_la_bd_de_test(
        "select count(*) from push_outbox where kind = 'ALERT' and user_id = :u",
        u=bea["user"]["id"],
    )
    assert despues.scalar_one() == alertas_antes
    tipos_de_ana = {e["type"] for e in await _de_la_partida(client, ana, partida)}
    assert "QUICK_MATCH_FINISHED" in tipos_de_ana


async def test_n2_the_ids_in_play_come_from_sql(client: AsyncClient):
    import contextlib

    from main import app as fastapi_app
    from src.config.dependencies import get_db_session
    from src.modules.quick_match.infrastructure.persistence.sqlalchemy.quick_match_unit_of_work import (
        SQLAlchemyQuickMatchUnitOfWork,
    )
    from src.modules.social.infrastructure.adapters.quick_matches_in_play_adapter import (
        QuickMatchesInPlayAdapter,
    )
    from src.modules.user.domain.value_objects.user_id import UserId

    ana, bea, partida = await _escena(client, "rq7")
    assert (await _reabre(client, ana, partida)).status_code == 200

    override = fastapi_app.dependency_overrides[get_db_session]
    async with contextlib.aclosing(override()) as sesiones:
        async for sesion in sesiones:
            adaptador = QuickMatchesInPlayAdapter(SQLAlchemyQuickMatchUnitOfWork(sesion))
            de_bea = await adaptador.in_play(UserId(bea["user"]["id"]))
            break

    assert (de_bea.total, de_bea.ids) == (1, frozenset({partida}))


async def test_r13_the_fourth_reopening_is_refused(client: AsyncClient):
    ana, _, partida = await _escena(client, "rq8")
    for _ in range(3):
        assert (await _reabre(client, ana, partida)).status_code == 200
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"/api/v1/quick-matches/{partida}/complete")).status_code == 200

    r = await _reabre(client, ana, partida)

    assert r.status_code == 409
    assert r.json()["error_code"] == "REOPEN_LIMIT_REACHED"
    set_auth_cookies(client, ana["cookies"])
    detalle = (await client.get(f"/api/v1/quick-matches/{partida}")).json()
    assert (detalle["can_reopen"], detalle["reopens_left"], detalle["status"]) == (
        False,
        0,
        "COMPLETED",
    )


@pytest.mark.parametrize("camino", ["a_mano", "sola"])
async def test_s1_s2_finished_again_it_goes_back_to_its_place(client: AsyncClient, camino: str):
    """
    Given una partida terminada cuyo resultado y logros se publicaron dos horas antes
    (así su fecha no coincide ni con ahora, el fin a mano, ni con cuándo se jugó, la
    del cierre automático) / When se reabre y se termina otra vez, a mano o sola /
    Then lo de Bea vuelve con la fecha de su primera publicación.
    """
    ana, bea, partida = await _escena(client, "rq9" + camino[0])
    await sql_en_la_bd_de_test(
        "update activity_events set published_at = published_at - interval '2 hours' "
        "where source_match_id = :p",
        p=partida,
    )
    antes = {(e["type"], e["published_at"]) for e in await _de_la_partida(client, bea, partida)}
    assert {t for t, _ in antes} >= {"QUICK_MATCH_FINISHED", "BIRDIE"}
    assert (await _reabre(client, ana, partida)).status_code == 200

    await _termina_otra_vez(client, ana, partida, camino)

    despues = {
        (e["type"], e["published_at"])
        for e in await _de_la_partida(client, bea, partida)
        if e["type"] != "QUICK_MATCH_REOPENED"
    }
    assert despues == antes


async def _termina_otra_vez(client: AsyncClient, ana: dict, partida: str, camino: str) -> None:
    """La reabierta, terminada a mano por su creadora o cerrada sola por el proceso."""
    if camino == "a_mano":
        set_auth_cookies(client, ana["cookies"])
        assert (await client.post(f"/api/v1/quick-matches/{partida}/complete")).status_code == 200
        return
    fabrica = fastapi_app.dependency_overrides[get_fabrica_de_sesiones]()
    reloj = ahora_utc_sin_zona() + timedelta(days=3)
    resumen = await CierreDePartidasRapidas(fabrica, reloj=lambda: reloj).vuelta()
    assert resumen is not None
    assert (resumen.completed, resumen.published) == (1, 1)


@pytest.mark.parametrize("camino", ["a_mano", "sola"])
async def test_s3_finished_again_the_alert_still_sounds(client: AsyncClient, camino: str):
    """
    Decisión del dueño (9 dic 2026). Given una partida terminada cuya alerta de
    «terminada» sonó hace más de 24 h / When se reabre y se termina otra vez, a mano o
    sola / Then Bea recibe otra ALERT: aunque el resultado vuelva a su sitio y no cuente
    como novedad, suena, con el límite de 24 h de siempre.
    """
    ana, bea, partida = await _escena(client, "rqa" + camino[0])
    # La alerta de la primera vez, de hace más de 24 h: ya no limita
    await sql_en_la_bd_de_test(
        "update push_outbox set created_at = created_at - interval '25 hours', "
        "finished_at = finished_at - interval '25 hours'"
    )
    assert (await _reabre(client, ana, partida)).status_code == 200

    await _termina_otra_vez(client, ana, partida, camino)

    terminadas = [f for f in await _cola() if f[2] == "QUICK_MATCH_FINISHED"]
    de_bea = [f[1] for f in terminadas if f[0] == bea["user"]["id"]]
    assert de_bea == ["ALERT", "ALERT"]


async def test_s4_two_cycles_keep_the_first_date_and_hidden_state(client: AsyncClient):
    """
    Given una partida cuya primera publicación fue dos horas antes y oculta / When se
    reabre y se termina dos veces (a mano y sola) / Then el resultado y los logros de
    Bea conservan la fecha y lo oculto de la PRIMERA publicación.
    """
    ana, bea, partida = await _escena(client, "rqc")
    # La primera publicación, dos horas antes y oculta a los amigos
    await sql_en_la_bd_de_test(
        "update activity_events set published_at = published_at - interval '2 hours', "
        "visible_to_friends = false where source_match_id = :p",
        p=partida,
    )
    leer = (
        "select type, published_at, visible_to_friends from activity_events "
        "where source_match_id = :p and user_id = :u and type <> 'QUICK_MATCH_REOPENED'"
    )
    antes = set(map(tuple, (await sql_en_la_bd_de_test(leer, p=partida, u=bea["user"]["id"]))))
    assert {t for t, _, _ in antes} >= {"QUICK_MATCH_FINISHED", "BIRDIE"}

    for camino in ("a_mano", "sola"):
        assert (await _reabre(client, ana, partida)).status_code == 200
        await _termina_otra_vez(client, ana, partida, camino)

    despues = set(map(tuple, (await sql_en_la_bd_de_test(leer, p=partida, u=bea["user"]["id"]))))
    assert despues == antes
