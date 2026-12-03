"""
GET /api/v1/users/me/badge, el número del icono (ADR-063, casos 10-16 de la tabla).

    #   caso                                                         | número
    ----|-----------------------------------------------------------|--------------------
    N1  sin sesión                                                   | 401
    N2  una cuenta nueva sin hándicap / con hándicap                 | 1 / 0
    N3  invitada a un torneo: la invitación y su aviso en Actividad   | 1, no 2
    N4  tres solicitudes de amistad recibidas                        | 1, como la tarjeta
    N5  una competición con de todo / tres                           | 6 / 16, con las
                                                                     |   MISMAS consultas
    N6  una plaza de la lista de espera sin ver y su aviso nuevo     | 1, no 2; vista la
                                                                     |   plaza, su aviso
                                                                     |   cuenta: 1, no 0
"""

from datetime import time, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.partida import Partida
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.hoja_de_salidas import HojaDeSalidas
from src.modules.competition.infrastructure.persistence.sqlalchemy.enrollment_repository import (
    SQLAlchemyEnrollmentRepository,
)
from src.modules.competition.infrastructure.persistence.sqlalchemy.partida_repository import (
    SQLAlchemyPartidaRepository,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.conftest import (
    _URL_DE_LA_BD_DE_TEST,
    activate_competition,
    create_authenticated_user,
    create_competition,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.helpers.feed_helper import insertar_eventos
from tests.integration.modules.competition.infrastructure.persistence.sqlalchemy.test_lo_que_espera_al_jugador_en_postgres import (
    _campo,
    _competicion,
    _en_partida,
    _invitacion,
    _partido,
    _ronda,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

RUTA = "/api/v1/users/me/badge"
CLAVE = "V@l1dP@ss123!"


async def _persona(client: AsyncClient, email: str, handicap: float | None = 10.0) -> dict:
    datos = await create_authenticated_user(client, email, CLAVE, "Ana", "Golf")
    if handicap is not None:
        await sql_en_la_bd_de_test(
            "update users set handicap = :h where id = :id", h=handicap, id=datos["user"]["id"]
        )
    return datos


async def _numero(client: AsyncClient, quien: dict) -> int:
    set_auth_cookies(client, quien["cookies"])
    r = await client.get(RUTA)
    assert r.status_code == 200, r.text
    return r.json()["count"]


async def test_badge_without_session_returns_401(client: AsyncClient):
    """N1. Given sin sesión / When se pide / Then 401."""
    client.cookies.clear()

    assert (await client.get(RUTA)).status_code == 401


async def test_badge_new_account_counts_missing_handicap(client: AsyncClient):
    """N2. Given una cuenta nueva sin hándicap / Then 1; con hándicap, 0."""
    sin = await _persona(client, "badge_n2a@example.com", handicap=None)
    con = await _persona(client, "badge_n2b@example.com")

    assert await _numero(client, sin) == 1
    assert await _numero(client, con) == 0


async def test_badge_invitation_and_its_activity_entry_count_once(client: AsyncClient):
    """
    N3. Given Ana invitada a un torneo: la invitación por contestar y su aviso nuevo en
        Actividad (que el contador de Actividad sí cuenta)
    When: Pide el número
    Then: 1
    """
    org = await _persona(client, "badge_n3o@example.com")
    ana = await _persona(client, "badge_n3a@example.com")
    competicion = await create_competition(client, org["cookies"])
    await activate_competition(client, org["cookies"], competicion["id"])
    set_auth_cookies(client, org["cookies"])
    enviada = await client.post(
        f"/api/v1/competitions/{competicion['id']}/invitations",
        json={"invitee_user_id": ana["user"]["id"]},
    )
    assert enviada.status_code == 201, enviada.text

    set_auth_cookies(client, ana["cookies"])
    actividad = (await client.get("/api/v1/users/me/feed/unseen-count")).json()["unseen_count"]

    assert actividad == 1
    assert await _numero(client, ana) == 1


async def test_badge_friend_requests_count_as_one(client: AsyncClient):
    """N4. Given tres solicitudes de amistad recibidas / When se pide / Then 1."""
    ana = await _persona(client, "badge_n4a@example.com")
    for i in range(3):
        otro = await _persona(client, f"badge_n4_{i}@example.com")
        set_auth_cookies(client, otro["cookies"])
        r = await client.post("/api/v1/friends/requests", json={"addressee_id": ana["user"]["id"]})
        assert r.status_code in (200, 201), r.text

    assert await _numero(client, ana) == 1


async def _con_de_todo(s: AsyncSession, yo: UserId, rival: UserId, org: UserId) -> None:
    """
    Una competición en juego con un partido mío en juego y una partida mía en juego, una
    ACTIVE de otro con una invitación para mí, una ACTIVE mía con una solicitud por
    aprobar, y una plaza asignada desde la lista de espera sin ver.
    """
    campo = await _campo(s, org)
    en_juego = await _competicion(s, org, "IN_PROGRESS")
    ronda = await _ronda(s, en_juego, campo)
    await _partido(s, ronda, yo, rival, en_juego=True)
    franja = await _ronda(s, en_juego, campo, hoja=HojaDeSalidas(time(9), time(10), 5, 4))
    partida = Partida.crear(en_juego.id, franja.id, 1, [_en_partida(yo), _en_partida(rival)])
    partida.empezar()
    await SQLAlchemyPartidaRepository(s).anadir([partida])
    await SQLAlchemyPartidaRepository(s).guardar([partida])

    activa = await _competicion(s, org, "ACTIVE")
    await _invitacion(s, activa, org, user=yo)

    mia = await _competicion(s, yo, "ACTIVE")
    await SQLAlchemyEnrollmentRepository(s).add(
        Enrollment.request(EnrollmentId(uuid4()), mia.id, rival)
    )

    cerrada = await _competicion(s, org, "CLOSED")
    otra_franja = await _ronda(
        s,
        cerrada,
        campo,
        dia=ahora_utc_sin_zona().date() + timedelta(days=5),
        hoja=HojaDeSalidas(time(9), time(10), 5, 4),
    )
    await s.execute(
        text(
            "INSERT INTO tee_window_places (id, competition_id, round_id, user_id, created_at,"
            " from_waiting_list_at) VALUES (:id, :c, :r, :u, now(), now())"
        ),
        {
            "id": str(uuid4()),
            "c": str(cerrada.id.value),
            "r": str(otra_franja.id.value),
            "u": str(yo.value),
        },
    )
    await s.flush()


async def _en_la_bd(funcion, *args) -> None:
    motor = create_async_engine(_URL_DE_LA_BD_DE_TEST["url"])
    try:
        async with AsyncSession(motor) as s:
            await funcion(s, *args)
            await s.commit()
    finally:
        await motor.dispose()


async def _numero_y_consultas(client: AsyncClient, quien: dict) -> tuple[int, int]:
    sentencias: list[str] = []

    def _cuenta(conn, cursor, statement, *args):
        sentencias.append(statement)

    set_auth_cookies(client, quien["cookies"])
    event.listen(Engine, "before_cursor_execute", _cuenta)
    try:
        r = await client.get(RUTA)
    finally:
        event.remove(Engine, "before_cursor_execute", _cuenta)
    assert r.status_code == 200, r.text
    return r.json()["count"], len(sentencias)


async def test_badge_costs_the_same_queries_with_one_or_three_competitions(client: AsyncClient):
    """
    N5. Given Ana (sin hándicap) con una tanda de todo —un partido y una partida en juego,
        una invitación, una solicitud por aprobar y una plaza sin ver— y Eva con tres
    When: Piden el número
    Then: 6 y 16, con el mismo número de consultas (sin N+1)
    """
    ana = await _persona(client, "badge_n5a@example.com", handicap=None)
    eva = await _persona(client, "badge_n5e@example.com", handicap=None)
    rival = await _persona(client, "badge_n5r@example.com")
    org = await _persona(client, "badge_n5o@example.com")

    def _id(datos: dict) -> UserId:
        return UserId(datos["user"]["id"])

    await _en_la_bd(_con_de_todo, _id(ana), _id(rival), _id(org))
    for _ in range(3):
        await _en_la_bd(_con_de_todo, _id(eva), _id(rival), _id(org))

    numero_ana, consultas_ana = await _numero_y_consultas(client, ana)
    numero_eva, consultas_eva = await _numero_y_consultas(client, eva)

    assert (numero_ana, numero_eva) == (6, 16)
    assert consultas_eva == consultas_ana


async def test_badge_place_notice_counts_once_and_again_when_place_is_seen(client: AsyncClient):
    """
    N6. Given una plaza asignada desde la lista de espera, sin ver, y su aviso nuevo en
        Actividad
    When: Ana pide el número, y otra vez tras marcar la plaza como vista
    Then: 1 (la plaza, no también su aviso); vista, 1 (ahora cuenta el aviso)
    """
    ana = await _persona(client, "badge_n6a@example.com")
    org = await _persona(client, "badge_n6o@example.com")
    franja: dict[str, str] = {}

    async def _plaza(s: AsyncSession) -> None:
        campo = await _campo(s, UserId(org["user"]["id"]))
        cerrada = await _competicion(s, UserId(org["user"]["id"]), "CLOSED")
        ronda = await _ronda(
            s,
            cerrada,
            campo,
            dia=ahora_utc_sin_zona().date() + timedelta(days=5),
            hoja=HojaDeSalidas(time(9), time(10), 5, 4),
        )
        franja["id"] = str(ronda.id.value)
        await s.execute(
            text(
                "INSERT INTO tee_window_places (id, competition_id, round_id, user_id,"
                " created_at, from_waiting_list_at) VALUES (:id, :c, :r, :u, now(), now())"
            ),
            {
                "id": str(uuid4()),
                "c": str(cerrada.id.value),
                "r": franja["id"],
                "u": ana["user"]["id"],
            },
        )

    await _en_la_bd(_plaza)
    await insertar_eventos(
        ana["user"]["id"],
        [ahora_utc_sin_zona()],
        tipo="PLACE_FROM_WAITING_LIST",
        visible_to_friends=False,
        source_match_id=franja["id"],
    )

    sin_ver = await _numero(client, ana)
    await sql_en_la_bd_de_test(
        "update tee_window_places set acknowledged_at = now() where round_id = :r", r=franja["id"]
    )
    vista = await _numero(client, ana)

    assert (sin_ver, vista) == (1, 1)
