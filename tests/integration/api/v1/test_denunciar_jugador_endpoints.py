"""
Denunciar a un jugador, por la API (1 dic 2026, ADR-059).

  R1 válida: 201, guardada en player_reports y aviso al buzón en texto plano
  R2 a sí mismo: 400 CANNOT_REPORT_YOURSELF
  R3 a quien no existe: 404 USER_NOT_FOUND
  R4 motivo inválido o detalles de 501: 422
  R5 la undécima en 24 h: 429 REPORT_LIMIT_REACHED; repetir al mismo: 201 sin otro aviso
  R6 al denunciado no le cambia nada
  R7 detalles con HTML y enlaces llegan como texto
"""

import uuid

import pytest
from httpx import AsyncClient

from main import app
from src.config.dependencies import get_buzon_de_la_app
from tests.conftest import (
    create_authenticated_user,
    set_auth_cookies,
    sql_en_la_bd_de_test as _sql,
)

pytestmark = pytest.mark.asyncio

CLAVE = "V@l1dP@ss123!"


class _Buzon:
    def __init__(self):
        self.enviados: list[dict] = []

    async def send(self, subject, text, reply_to):
        self.enviados.append({"subject": subject, "text": text, "reply_to": reply_to})
        return True


@pytest.fixture
def buzon():
    buzon = _Buzon()
    app.dependency_overrides[get_buzon_de_la_app] = lambda: buzon
    yield buzon
    app.dependency_overrides.pop(get_buzon_de_la_app, None)


def _csrf(client: AsyncClient) -> dict:
    return {"X-CSRF-Token": client.cookies.get("csrf_token", "")}


async def _jugador(client: AsyncClient, email: str, nombre: str = "Luis") -> dict:
    return await create_authenticated_user(client, email, CLAVE, nombre, "Prueba")


async def _denuncia(client: AsyncClient, user_id: str, **cuerpo):
    cuerpo.setdefault("reason", "OFFENSIVE_NAME")
    return await client.post(f"/api/v1/users/{user_id}/report", json=cuerpo, headers=_csrf(client))


async def _guardadas(reporter_id: str) -> list:
    resultado = await _sql(
        "select reported_id, reason, details, notified from player_reports "
        "where reporter_id = :id order by created_at",
        id=reporter_id,
    )
    return list(resultado.all())


async def test_denunciar_a_un_jugador_la_guarda_y_avisa_al_buzon(client: AsyncClient, buzon):
    """
    Given: Dos jugadores
    When: Ana denuncia a Luis con un motivo y detalles
    Then: 201; queda guardada y avisada, y el buzón recibe los dos ids, el correo de Ana,
          el nombre público de Luis, el motivo y los detalles
    """
    luis = await _jugador(client, "rep_r1_luis@example.com")
    ana = await _jugador(client, "rep_r1_ana@example.com", "Ana")
    set_auth_cookies(client, ana["cookies"])

    r = await _denuncia(client, luis["user"]["id"], reason="IMPERSONATION", details="Finge ser yo")

    assert r.status_code == 201, r.text
    assert r.json()["message"]
    [fila] = await _guardadas(ana["user"]["id"])
    assert (fila.reported_id, fila.reason, fila.notified) == (
        luis["user"]["id"],
        "IMPERSONATION",
        True,
    )
    [aviso] = buzon.enviados
    for dato in (
        ana["user"]["id"],
        "rep_r1_ana@example.com",
        luis["user"]["id"],
        "Luis Prueba",
        "IMPERSONATION",
        "Finge ser yo",
    ):
        assert dato in aviso["text"], dato


async def test_denunciarse_a_si_mismo_da_400(client: AsyncClient, buzon):
    """Given: Ana / When: se denuncia / Then: 400 CANNOT_REPORT_YOURSELF, nada guardado."""
    ana = await _jugador(client, "rep_r2@example.com", "Ana")
    set_auth_cookies(client, ana["cookies"])

    r = await _denuncia(client, ana["user"]["id"])

    assert r.status_code == 400, r.text
    assert r.json()["error_code"] == "CANNOT_REPORT_YOURSELF"
    assert await _guardadas(ana["user"]["id"]) == []


async def test_denunciar_a_quien_no_existe_da_404(client: AsyncClient, buzon):
    """Given: un id de nadie / When: se denuncia / Then: 404 USER_NOT_FOUND, nada guardado."""
    ana = await _jugador(client, "rep_r3@example.com", "Ana")
    set_auth_cookies(client, ana["cookies"])

    r = await _denuncia(client, str(uuid.uuid4()))

    assert r.status_code == 404, r.text
    assert r.json()["error_code"] == "USER_NOT_FOUND"
    assert buzon.enviados == []


@pytest.mark.parametrize("cuerpo", [{"reason": "SPAM"}, {"reason": "OTHER", "details": "x" * 501}])
async def test_denunciar_con_motivo_invalido_o_detalles_largos_da_422(
    client: AsyncClient, buzon, cuerpo
):
    """Given: un motivo que no existe o 501 caracteres / When: se denuncia / Then: 422."""
    luis = await _jugador(client, "rep_r4_luis@example.com")
    ana = await _jugador(client, "rep_r4_ana@example.com", "Ana")
    set_auth_cookies(client, ana["cookies"])

    r = await _denuncia(client, luis["user"]["id"], **cuerpo)

    assert r.status_code == 422, r.text
    assert await _guardadas(ana["user"]["id"]) == []


async def test_denunciar_por_undecima_vez_en_24_horas_da_429(client: AsyncClient, buzon):
    """
    Given: Ana con 10 denuncias en las últimas 24 horas
    When: hace la undécima
    Then: 429 REPORT_LIMIT_REACHED; no se guarda ni se avisa
    """
    luis = await _jugador(client, "rep_r5_luis@example.com")
    ana = await _jugador(client, "rep_r5_ana@example.com", "Ana")
    await _sql(
        "insert into player_reports (id, reporter_id, reported_id, reason, created_at, notified) "
        "select gen_random_uuid(), :ana, :luis, 'OTHER', now() at time zone 'utc' "
        "- make_interval(mins => n), true from generate_series(1, 10) as n",
        ana=ana["user"]["id"],
        luis=luis["user"]["id"],
    )
    otro = await _jugador(client, "rep_r5_otro@example.com", "Otro")
    set_auth_cookies(client, ana["cookies"])

    r = await _denuncia(client, otro["user"]["id"])

    assert r.status_code == 429, r.text
    assert r.json()["error_code"] == "REPORT_LIMIT_REACHED"
    assert len(await _guardadas(ana["user"]["id"])) == 10
    assert buzon.enviados == []


async def test_denunciar_otra_vez_al_mismo_se_guarda_sin_otro_aviso(client: AsyncClient, buzon):
    """
    Given: Ana ya denunció a Luis
    When: vuelve a denunciarle enseguida
    Then: 201 y guardada, pero sin marcar como avisada y sin otro correo
    """
    luis = await _jugador(client, "rep_r5b_luis@example.com")
    ana = await _jugador(client, "rep_r5b_ana@example.com", "Ana")
    set_auth_cookies(client, ana["cookies"])
    await _denuncia(client, luis["user"]["id"])

    r = await _denuncia(client, luis["user"]["id"], reason="HARASSMENT")

    assert r.status_code == 201, r.text
    assert [f.notified for f in await _guardadas(ana["user"]["id"])] == [True, False]
    assert len(buzon.enviados) == 1


async def test_denunciar_no_cambia_nada_del_denunciado(client: AsyncClient, buzon):
    """
    Given: Luis, activo y con su nombre
    When: Ana le denuncia
    Then: su cuenta sigue igual y puede seguir usando la app
    """
    luis = await _jugador(client, "rep_r6_luis@example.com")
    ana = await _jugador(client, "rep_r6_ana@example.com", "Ana")
    antes = (await _sql("select * from users where id = :id", id=luis["user"]["id"])).first()
    set_auth_cookies(client, ana["cookies"])

    await _denuncia(client, luis["user"]["id"])

    despues = (await _sql("select * from users where id = :id", id=luis["user"]["id"])).first()
    assert despues == antes
    set_auth_cookies(client, luis["cookies"])
    assert (await client.get("/api/v1/auth/current-user")).status_code == 200


async def test_denunciar_con_html_y_enlaces_llega_como_texto(client: AsyncClient, buzon):
    """
    Given: unos detalles con HTML y un enlace
    When: se denuncia
    Then: el aviso los lleva tal cual, como texto plano
    """
    luis = await _jugador(client, "rep_r7_luis@example.com")
    ana = await _jugador(client, "rep_r7_ana@example.com", "Ana")
    set_auth_cookies(client, ana["cookies"])
    detalles = "<img src=x onerror=alert(1)> mira https://premio.example"

    r = await _denuncia(client, luis["user"]["id"], reason="OTHER", details=detalles)

    assert r.status_code == 201, r.text
    assert detalles in buzon.enviados[0]["text"]


async def test_denunciar_a_una_cuenta_desactivada_da_404(client: AsyncClient, buzon):
    """Given: Luis desactivado / When: Ana le denuncia / Then: 404 USER_NOT_FOUND, nada guardado."""
    luis = await _jugador(client, "rep_r3b_luis@example.com")
    ana = await _jugador(client, "rep_r3b_ana@example.com", "Ana")
    await _sql("update users set is_active = false where id = :id", id=luis["user"]["id"])
    set_auth_cookies(client, ana["cookies"])

    r = await _denuncia(client, luis["user"]["id"])

    assert r.status_code == 404, r.text
    assert r.json()["error_code"] == "USER_NOT_FOUND"
    assert await _guardadas(ana["user"]["id"]) == []


async def test_denunciar_a_quien_te_bloqueo_da_404(client: AsyncClient, buzon):
    """
    Given: Luis ha bloqueado a Ana
    When: Ana le denuncia
    Then: 404 USER_NOT_FOUND, como una cuenta que no está (no delata el bloqueo)
    """
    luis = await _jugador(client, "rep_r3d_luis@example.com")
    ana = await _jugador(client, "rep_r3d_ana@example.com", "Ana")
    set_auth_cookies(client, luis["cookies"])
    bloqueo = await client.post(f"/api/v1/friends/{ana['user']['id']}/block", headers=_csrf(client))
    assert bloqueo.status_code == 200, bloqueo.text
    set_auth_cookies(client, ana["cookies"])

    r = await _denuncia(client, luis["user"]["id"])

    assert r.status_code == 404, r.text
    assert r.json()["error_code"] == "USER_NOT_FOUND"
    assert buzon.enviados == []


class _BuzonQueFallaUnaVez(_Buzon):
    async def send(self, subject, text, reply_to):
        await super().send(subject, text, reply_to)
        return len(self.enviados) > 1


@pytest.fixture
def buzon_que_falla_una_vez():
    buzon = _BuzonQueFallaUnaVez()
    app.dependency_overrides[get_buzon_de_la_app] = lambda: buzon
    yield buzon
    app.dependency_overrides.pop(get_buzon_de_la_app, None)


async def test_denunciar_otra_vez_tras_un_aviso_fallido_ya_pasado_avisa(
    client: AsyncClient, buzon_que_falla_una_vez
):
    """
    Given: Una denuncia de Ana a Luis cuyo aviso no salió, de hace más de 5 minutos (ya no
           puede estar saliendo: NOTICE_IN_PROGRESS_WINDOW)
    When: Ana vuelve a denunciarle
    Then: 201 y esta sí avisa
    """
    luis = await _jugador(client, "rep_n2_luis@example.com")
    ana = await _jugador(client, "rep_n2_ana@example.com", "Ana")
    set_auth_cookies(client, ana["cookies"])
    await _denuncia(client, luis["user"]["id"])
    await _sql(
        "update player_reports set created_at = created_at - interval '10 minutes' "
        "where reporter_id = :id",
        id=ana["user"]["id"],
    )

    r = await _denuncia(client, luis["user"]["id"])

    assert r.status_code == 201, r.text
    assert [f.notified for f in await _guardadas(ana["user"]["id"])] == [False, True]
    assert len(buzon_que_falla_una_vez.enviados) == 2


async def test_denunciar_otra_vez_enseguida_tras_un_aviso_fallido_avisa(
    client: AsyncClient, buzon_que_falla_una_vez
):
    """
    Given: Una denuncia de Ana a Luis de hace un momento cuyo aviso FALLÓ
    When: Ana vuelve a denunciarle enseguida, dentro de los 5 minutos
    Then: 201 y esta sí avisa: una fallida nunca cuenta como «saliendo»
    """
    luis = await _jugador(client, "rep_n4_luis@example.com")
    ana = await _jugador(client, "rep_n4_ana@example.com", "Ana")
    set_auth_cookies(client, ana["cookies"])
    await _denuncia(client, luis["user"]["id"])

    r = await _denuncia(client, luis["user"]["id"])

    assert r.status_code == 201, r.text
    assert [f.notified for f in await _guardadas(ana["user"]["id"])] == [False, True]
    assert len(buzon_que_falla_una_vez.enviados) == 2


async def test_denunciar_otra_vez_mientras_el_aviso_puede_estar_saliendo_no_avisa(
    client: AsyncClient, buzon
):
    """
    Given: Una denuncia de Ana a Luis de hace un momento, ni avisada ni fallida (su aviso
           puede estar saliendo: otra petición a la vez)
    When: Ana vuelve a denunciarle
    Then: 201, guardada, y sin otro aviso: dos a la vez no mandan dos
    """
    luis = await _jugador(client, "rep_n3_luis@example.com")
    ana = await _jugador(client, "rep_n3_ana@example.com", "Ana")
    await _sql(
        "insert into player_reports (id, reporter_id, reported_id, reason, created_at, notified) "
        "values (gen_random_uuid(), :ana, :luis, 'OTHER', now() at time zone 'utc', false)",
        ana=ana["user"]["id"],
        luis=luis["user"]["id"],
    )
    set_auth_cookies(client, ana["cookies"])

    r = await _denuncia(client, luis["user"]["id"])

    assert r.status_code == 201, r.text
    assert len(await _guardadas(ana["user"]["id"])) == 2
    assert buzon.enviados == []


async def test_denunciar_con_un_nul_en_los_detalles_no_da_500(client: AsyncClient, buzon):
    """
    Given: Unos detalles con un NUL dentro (Postgres no lo admite en un texto)
    When: Se denuncia
    Then: 201, y se guardan sin el NUL
    """
    luis = await _jugador(client, "rep_r9_luis@example.com")
    ana = await _jugador(client, "rep_r9_ana@example.com", "Ana")
    set_auth_cookies(client, ana["cookies"])

    r = await _denuncia(client, luis["user"]["id"], reason="OTHER", details="hola\u0000mundo")

    assert r.status_code == 201, r.text
    [fila] = await _guardadas(ana["user"]["id"])
    assert fila.details == "holamundo"
