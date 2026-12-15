"""
Las carreras de los enlaces de invitación, sobre PostgreSQL y con los casos de uso (ADR-066,
ADR-067).

Sin esperas fijas (BE #156): el orden se fuerza con ganchos en el punto exacto y esperando
a que PostgreSQL tenga a la otra transacción esperando el bloqueo de verdad.

| Caso | Situación                                                  | Resultado                 |
|------|------------------------------------------------------------|---------------------------|
| K1   | Se forman los equipos entre leer la ficha y bloquear       | CLOSED: se relee tras el  |
|      | el torneo                                                  | bloqueo                   |
| K2   | Se quita la franja entre leer la ficha y bloquear el       | FULL: las rondas se       |
|      | torneo (lleno sin franjas)                                 | releen tras el bloqueo    |
| K3   | Dos bloqueados entre sí entran a la vez en una partida,    | Entra uno; el otro CLOSED |
|      | cada uno por su hueco                                      |                           |
| K4   | Dos «sacar otro» a la vez desde enlaces anulados distintos | Dos enlaces distintos;    |
|      |                                                            | uno vivo, el último       |
| K5   | Borrar la cuenta mientras crea su enlace                   | El enlace queda anulado   |
| K6   | Al crear, el vivo que choca se anula antes de leerlo       | Se reintenta: uno nuevo   |
| K7   | Dos avisos de la misma entrada se publican a la vez        | Una sola alerta: el       |
|      |                                                            | segundo ve el primero     |
| K8   | Dos entran a la vez con el mismo enlace personal           | Lo ocupa uno; el otro     |
|      |                                                            | espera al enlace y ve que |
|      |                                                            | ya se usó: ALREADY_USED   |
| K12  | El creador saca otro o lo anula mientras alguien entra     | Espera a la entrada: entra|
|      |                                                            | ; sacar otro, 404 (el     |
|      |                                                            | hueco ya no está libre);  |
|      |                                                            | anular, lo anula          |
| K13  | Falla guardar el enlace gastado                            | Nadie ocupa el hueco      |
| K15  | El creador pide el enlace de un hueco mientras lo quita    | Pedirlo espera al destino |
|      | en otra petición                                           | y relee: 404, sin dejar   |
|      |                                                            | uno vivo                  |
| K16  | El creador pide el enlace de un hueco y, con el destino ya | Quitar espera a que se    |
|      | bloqueado (releído el hueco), lo quita en otra petición    | cree y lo anula: no queda |
|      |                                                            | uno vivo                  |
| K17  | El creador saca otro desde uno ya anulado del hueco        | Espera al vivo y relee el |
|      | mientras alguien entra con el vivo                         | hueco: 404, sin anular    |
| K18  | Doble pulsación: el mismo entra dos veces a la vez         | Entra una vez; la otra,   |
|      |                                                            | `already_in`              |
| K19  | Falla guardar el hueco tras volcar el enlace gastado       | Nada queda: enlace sin    |
|      |                                                            | gastar y hueco libre; al  |
|      |                                                            | reintentar, entra         |
| K14  | El creador quita el hueco mientras alguien entra con su    | Sin interbloqueo ni 500:  |
|      | enlace (y al revés)                                        | quitar espera a la entrada|
|      |                                                            | y ya no hay hueco; entrar |
|      |                                                            | espera a quitar y ve el   |
|      |                                                            | enlace anulado            |
| K20  | El organizador pide el enlace de una invitación personal y,| Retirarla espera a que se |
|      | ya releída con el destino bloqueado, la retira a la vez    | cree y lo anula: no queda |
|      |                                                            | uno vivo de una retirada  |
| K21  | Pide el enlace de una invitación personal mientras la      | Pedirlo espera al destino |
|      | retira                                                     | y relee: 404, sin dejar   |
|      |                                                            | uno vivo                  |
| K22  | Juan entra con su enlace personal mientras Ana retira la   | Sin interbloqueo: entrar  |
|      | invitación (ya bloqueado el torneo)                        | espera y ve el enlace     |
|      |                                                            | anulado: REVOKED          |
| K23  | «Confirmar e iniciar» la del asistente con Bea como    | Sin interbloqueo: iniciar |
|      | amiga mientras Bea entra con el enlace de su sitio     | espera a la partida, y Bea|
|      |                                                        | (ya dentro) no se repite  |
| K24  | «Cancelar» el asistente mientras alguien entra con el  | Borrar espera al enlace;  |
|      | enlace de un sitio                                     | entra y después se borra  |
|      |                                                        | todo, el enlace anulado   |
| K9   | Apagar la aprobación en el enlace y en el anulado a la vez | Entran las que caben, de  |
|      | con más solicitudes que plazas                             | una en una; nunca de más  |
| K10  | Aprobar en bloque falla a medias                           | Nada cambia: el           |
|      |                                                            | interruptor sigue         |
|      |                                                            | encendido, nadie entra    |
| K11  | Entra alguien con el enlace mientras se aprueba en bloque  | Espera al enlace: no      |
|      |                                                            | adelanta a la solicitud   |
"""

import asyncio
import contextlib
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from main import app as fastapi_app
from src.config.dependencies import get_buzon_de_la_app, get_db_session
from src.config.dependencies.comun import (
    get_competition_uow,
    get_golf_course_uow,
    get_quick_match_uow,
    get_social_uow,
    get_uow,
)
from src.config.dependencies.enlaces import (
    get_aviso_de_entrada_por_enlace,
    get_bloqueos_de_los_enlaces,
    get_destinos_de_los_enlaces,
    get_get_my_invite_link_use_case,
    get_invite_link_signer,
    get_invite_link_uow,
    get_join_by_invite_link_use_case,
    get_rotate_invite_link_use_case,
    get_set_invite_link_approval_use_case,
)
from src.modules.invite_link.application.dto.invite_link_dto import (
    GetMyInviteLinkRequestDTO,
    InviteLinkActionRequestDTO,
    JoinByInviteLinkRequestDTO,
    SetInviteLinkApprovalRequestDTO,
)
from src.modules.invite_link.application.exceptions import (
    InviteLinkNotAvailableError,
    InviteLinkNotFoundError,
    MotivoNoDisponible,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.persistence.sqlalchemy.invite_link_repository import (
    SQLAlchemyInviteLinkRepository,
)
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.ayudas_de_la_cola import hexadecimal
from tests.conftest import (
    add_one_session,
    create_admin_user,
    create_authenticated_user,
    create_competition,
    inscrito_por_invitacion,
    set_auth_cookies,
    sql_en_la_bd_de_test,
)
from tests.integration.api.v1.test_quick_match_endpoints import _create_approved_golf_course

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "P@ssw0rd123!"
SITIO = "https://www.comebackgolf.com"
COMP, QM = InviteTargetKind.COMPETITION, InviteTargetKind.QUICK_MATCH


@contextlib.asynccontextmanager
async def _sesion():
    """Una sesión propia sobre la BD del test, como la de una petición."""
    override = fastapi_app.dependency_overrides[get_db_session]
    async with contextlib.aclosing(override()) as sesiones:
        async for sesion in sesiones:
            yield sesion
            return


def _casos(sesion) -> SimpleNamespace:
    """Los casos de uso de los enlaces, montados como en la API, sobre esa sesión."""
    users = get_uow(sesion)
    destinos = get_destinos_de_los_enlaces(
        get_competition_uow(sesion),
        users,
        None,
        SIN_AVISOS,
        get_quick_match_uow(sesion),
        get_golf_course_uow(sesion),
        get_social_uow(sesion),
    )
    uow, firma = get_invite_link_uow(sesion), get_invite_link_signer()
    # Con sus piezas, no con los `Depends` de sus parámetros por defecto (CodeRabbit)
    aviso = get_aviso_de_entrada_por_enlace(get_social_uow(sesion), users, SIN_AVISOS)
    return SimpleNamespace(
        mio=get_get_my_invite_link_use_case(uow, destinos, firma, SITIO, users),
        rotar=get_rotate_invite_link_use_case(uow, destinos, firma, SITIO, users),
        aprobacion=get_set_invite_link_approval_use_case(uow, destinos, firma, SITIO, users, aviso),
        entrar=get_join_by_invite_link_use_case(
            uow,
            destinos,
            firma,
            get_bloqueos_de_los_enlaces(get_social_uow(sesion)),
            aviso,
            users,
        ),
    )


async def _mio(persona, kind, target_id, hueco=None):
    async with _sesion() as sesion:
        return await _casos(sesion).mio.execute(
            GetMyInviteLinkRequestDTO(
                user_id=persona["user"]["id"],
                target_kind=kind,
                target_id=target_id,
                personal_for=hueco,
            )
        )


async def _rotar(persona, link_id):
    async with _sesion() as sesion:
        return await _casos(sesion).rotar.execute(
            InviteLinkActionRequestDTO(user_id=persona["user"]["id"], link_id=link_id)
        )


async def _entrar(persona, token):
    async with _sesion() as sesion:
        return await _casos(sesion).entrar.execute(
            JoinByInviteLinkRequestDTO(token=token, user_id=persona["user"]["id"])
        )


async def _hueco(client, ana, partida, nombre) -> str:
    """Un hueco de la partida de Ana, con barra y hándicap (ADR-067)."""
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(
        f"/api/v1/quick-matches/{partida}/participants/guest",
        json={
            "first_name": nombre,
            "handicap": 18.0,
            "tee_color": "WHITE",
            "tee_gender": "MALE",
            "reserved_for_link": True,
        },
    )
    assert r.status_code == 201, r.text
    return next(p for p in r.json()["participants"] if p["name"] == nombre)["participant_id"]


async def _aprobacion(persona, link_id, valor: bool):
    async with _sesion() as sesion:
        return await _casos(sesion).aprobacion.execute(
            SetInviteLinkApprovalRequestDTO(
                user_id=persona["user"]["id"], link_id=link_id, requires_approval=valor
            )
        )


async def _persona(client, nombre) -> dict:
    return await create_authenticated_user(
        client, f"kar_{nombre.lower()}_{uuid.uuid4().hex[:6]}@test.com", CLAVE, nombre, "Carrera"
    )


async def _hasta_que_espere(patron: str, o_si, tope=500) -> bool:
    """True en cuanto alguien espera un bloqueo en una sentencia como `patron`; False si
    antes `o_si()` dice que el otro pasó sin esperar."""
    for _ in range(tope):
        fila = await sql_en_la_bd_de_test(
            "select count(*) from pg_stat_activity where datname = current_database() "
            "and wait_event_type = 'Lock' and query ilike :patron",
            patron=patron,
        )
        if fila.scalar() > 0:
            return True
        if o_si():
            return False
        await asyncio.sleep(0.02)
    raise AssertionError(f"nadie llegó a esperar en {patron}")


# Lo más que se espera a un punto de una carrera: si no llega, el test falla (no se cuelga)
PLAZO = 30.0


async def _al_punto(evento: asyncio.Event, tarea: asyncio.Task, plazo: float = PLAZO) -> None:
    """
    Espera a que `tarea` llegue al punto de la carrera (`evento`) o termine antes, con
    plazo. Si terminó sin llegar, sale su fallo (o se dice que no llegó); si se agota el
    plazo, falla.
    """
    espera = asyncio.ensure_future(evento.wait())
    try:
        await asyncio.wait({espera, tarea}, timeout=plazo, return_when=asyncio.FIRST_COMPLETED)
    finally:
        espera.cancel()
    if evento.is_set():
        return
    if tarea.done():
        tarea.result()
        raise AssertionError("la primera terminó sin llegar al punto de la carrera")
    raise AssertionError(f"la primera no llegó al punto de la carrera en {plazo} s")


@contextlib.asynccontextmanager
async def _tareas():
    """Las tareas de una carrera: al salir, las que sigan vivas se cancelan y se esperan."""
    vivas: list[asyncio.Task] = []
    try:
        yield vivas
    finally:
        for tarea in vivas:
            if not tarea.done():
                tarea.cancel()
        await asyncio.gather(*vivas, return_exceptions=True)


async def _junto(*cosas, excepciones: bool = False):
    """Espera a todas, con plazo."""
    return await asyncio.wait_for(
        asyncio.gather(*cosas, return_exceptions=excepciones), timeout=PLAZO
    )


async def _torneo(client, ana, **mas) -> dict:
    inicio = ahora_utc_sin_zona().date() + timedelta(days=30)
    datos = {
        "name": "Copa de Carreras",
        "start_date": inicio.isoformat(),
        "end_date": inicio.isoformat(),
        "main_country": "ES",
        "play_mode": "HANDICAP",
        "visibility": "PRIVATE",
        **mas,
    }
    return await create_competition(client, ana["cookies"], datos)


async def test_teams_formed_between_card_and_lock_close_the_door(client, monkeypatch):
    """
    Given: Bea entrando con el enlace, con la ficha del torneo ya leída (sin equipos)
    When: se forman los equipos justo antes de que bloquee el torneo
    Then: CLOSED: con el torneo bloqueado se relee si tiene equipos (K1)
    """
    from src.modules.competition.application.use_cases import (
        join_competition_by_invite_link_use_case as caso,
    )

    ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
    torneo = await _torneo(client, ana)
    enlace = await _mio(ana, COMP, torneo["id"])
    original = caso.bloquea_la_cuenta_activa

    async def equipos_y_bloquea(usuarios, user_id, **kwargs):
        await sql_en_la_bd_de_test(
            "insert into team_assignments (id, competition_id, mode, team_a_player_ids, "
            "team_b_player_ids, created_at) values (:id, :c, 'MANUAL', '[]', '[]', now())",
            id=str(uuid.uuid4()),
            c=torneo["id"],
        )
        return await original(usuarios, user_id, **kwargs)

    monkeypatch.setattr(caso, "bloquea_la_cuenta_activa", equipos_y_bloquea)

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await _entrar(bea, enlace.token)

    assert error.value.reason is MotivoNoDisponible.CLOSED


async def test_window_removed_between_card_and_lock_rereads_rounds(client, monkeypatch):
    """
    Given: un Stableford de 2 plazas ocupadas, con una franja (que hace que no mande el
           máximo); Carla entrando con la ficha ya leída
    When: se quita la franja justo antes de que bloquee el torneo
    Then: FULL: con el torneo bloqueado se releen sus rondas y vuelve a mandar el máximo (K2)
    """
    from src.modules.competition.application.use_cases import (
        join_competition_by_invite_link_use_case as caso,
    )

    ana, bea, carla = [await _persona(client, n) for n in ("Ana", "Bea", "Carla")]
    for persona in (ana, bea, carla):
        await sql_en_la_bd_de_test(
            "update users set handicap = 15.0 where id = :u", u=persona["user"]["id"]
        )
    torneo = await _torneo(
        client,
        ana,
        tournament_type="STABLEFORD",
        stroke_play={"category_limits": [12.0]},
        max_players=2,
    )
    await inscrito_por_invitacion(client, ana["cookies"], torneo["id"], bea)
    await add_one_session(client, ana["cookies"], torneo)
    enlace = await _mio(ana, COMP, torneo["id"])
    original = caso.bloquea_la_cuenta_activa

    async def sin_franja_y_bloquea(usuarios, user_id, **kwargs):
        await sql_en_la_bd_de_test("delete from rounds where competition_id = :c", c=torneo["id"])
        return await original(usuarios, user_id, **kwargs)

    monkeypatch.setattr(caso, "bloquea_la_cuenta_activa", sin_franja_y_bloquea)

    with pytest.raises(InviteLinkNotAvailableError) as error:
        await _entrar(carla, enlace.token)

    assert error.value.reason is MotivoNoDisponible.FULL


async def test_two_players_blocked_with_each_other_cannot_both_enter(client, monkeypatch):
    """
    Given: la partida de Ana con dos huecos; Bea bloqueó a Carla
    When: Bea entra por el suyo y, con ella ya dentro de la partida bloqueada, Carla por el
          suyo
    Then: entra Bea; Carla, CLOSED: se mira con los que juegan ahora, en la misma
          transacción (K3)
    """
    from src.modules.quick_match.application.use_cases import (
        claim_reserved_slot_use_case as caso,
    )

    ana, bea, carla = [await _persona(client, n) for n in ("Ana", "Bea", "Carla")]
    admin = await create_admin_user(
        client, f"kar_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Carrera"
    )
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(
            "/api/v1/quick-matches", json={"golf_course_id": campo, "scoring_format": "STABLEFORD"}
        )
    ).json()["id"]
    set_auth_cookies(client, bea["cookies"])
    bloqueo = await client.post(f"/api/v1/friends/{carla['user']['id']}/block")
    assert bloqueo.status_code in (200, 201), bloqueo.text
    de_bea = await _mio(ana, QM, partida, await _hueco(client, ana, partida, "Uno"))
    de_carla = await _mio(ana, QM, partida, await _hueco(client, ana, partida, "Dos"))
    original = caso.bloquea_la_cuenta_activa
    llegadas: list[int] = []
    bea_dentro = asyncio.Event()

    async def bloquea_a_la_vez(usuarios, user_id, **kwargs):
        llegadas.append(1)
        if len(llegadas) == 1:
            bea_dentro.set()
            await _hasta_que_espere("SELECT quick_matches.%", lambda: len(llegadas) > 1)
        return await original(usuarios, user_id, **kwargs)

    monkeypatch.setattr(caso, "bloquea_la_cuenta_activa", bloquea_a_la_vez)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_entrar(bea, de_bea.token))
        tareas.append(primera)
        await _al_punto(bea_dentro, primera)
        resultados = await _junto(primera, _entrar(carla, de_carla.token), excepciones=True)

    assert resultados[0].already_in is False
    assert isinstance(resultados[1], InviteLinkNotAvailableError), resultados[1]
    assert resultados[1].reason is MotivoNoDisponible.CLOSED


async def test_two_rotations_from_different_revoked_links_give_two_links(client, monkeypatch):
    """
    Given: dos enlaces ya anulados (A y B) y el vivo que los sustituyó
    When: se saca otro desde A y, con esa rotación a medias, otro desde B
    Then: dos enlaces nuevos distintos; queda vivo uno, el último (K4)
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)
    a = await _mio(ana, COMP, torneo["id"])
    b = await _rotar(ana, a.id)
    await _rotar(ana, b.id)
    original = SQLAlchemyInviteLinkRepository.add_unless_one_is_live
    llegadas: list[int] = []
    primera_dentro = asyncio.Event()

    async def alta_a_la_vez(self, link):
        llegadas.append(1)
        if len(llegadas) == 1:
            primera_dentro.set()
            await _hasta_que_espere("SELECT %", lambda: len(llegadas) > 1)
        return await original(self, link)

    monkeypatch.setattr(SQLAlchemyInviteLinkRepository, "add_unless_one_is_live", alta_a_la_vez)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_rotar(ana, a.id))
        tareas.append(primera)
        await _al_punto(primera_dentro, primera)
        desde_a, desde_b = await _junto(primera, _rotar(ana, b.id))

    assert desde_a.id != desde_b.id
    vivos = await sql_en_la_bd_de_test(
        "select id from invite_links where target_id = :t and revoked_at is null",
        t=torneo["id"],
    )
    assert [str(f.id) for f in vivos.all()] == [str(desde_b.id)]


async def test_account_deleted_while_creating_link_leaves_it_revoked(client, monkeypatch):
    """
    Given: Ana creando el enlace de su torneo (terminado: si no, no se deja borrar)
    When: borra su cuenta con la creación a medias
    Then: el borrado espera a la creación (la cuenta bloqueada) y anula el enlace (K5)
    """
    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)
    await sql_en_la_bd_de_test(
        "update competitions set status = 'COMPLETED' where id = :c", c=torneo["id"]
    )
    original = SQLAlchemyInviteLinkRepository.add_unless_one_is_live
    borrado: list = []
    creando = asyncio.Event()

    async def alta_esperando(self, link):
        creando.set()
        await _hasta_que_espere("SELECT users.%", lambda: bool(borrado))
        return await original(self, link)

    monkeypatch.setattr(SQLAlchemyInviteLinkRepository, "add_unless_one_is_live", alta_esperando)

    class _Buzon:
        async def send(self, subject, text, reply_to):
            return True

    fastapi_app.dependency_overrides[get_buzon_de_la_app] = _Buzon

    async def borra():
        cookies = ana["cookies"]
        async with AsyncClient(
            transport=ASGITransport(app=fastapi_app),
            base_url="http://test",
            headers={"X-Test-Client-ID": f"kar-{uuid.uuid4()}"},
            cookies=cookies,
        ) as propio:
            r = await propio.post(
                "/api/v1/users/me/delete",
                json={"password": CLAVE},
                headers={"X-CSRF-Token": cookies.get("csrf_token", "")},
            )
        borrado.append(r)
        return r

    try:
        async with _tareas() as tareas:
            creacion = asyncio.create_task(_mio(ana, COMP, torneo["id"]))
            tareas.append(creacion)
            await _al_punto(creando, creacion)
            enlace, respuesta = await _junto(creacion, borra())
    finally:
        fastapi_app.dependency_overrides.pop(get_buzon_de_la_app, None)

    assert respuesta.status_code == 200, respuesta.text
    fila = await sql_en_la_bd_de_test(
        "select revoked_at from invite_links where id = :id", id=str(enlace.id)
    )
    assert fila.scalar() is not None


async def test_live_link_revoked_after_conflict_retries_insert(client, monkeypatch):
    """
    Given: un enlace vivo del torneo, y otro que se da de alta a la vez y choca con él
    When: el vivo se anula entre el choque y la lectura del vivo
    Then: se reintenta: queda el nuevo, vivo, sin error (K6)
    """
    from src.modules.invite_link.domain.entities.invite_link import InviteLink
    from src.modules.user.domain.value_objects.user_id import UserId

    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)
    vivo = await _mio(ana, COMP, torneo["id"])
    original = SQLAlchemyInviteLinkRepository.find_live_for_target
    anulado: list[int] = []

    async def anulado_antes_de_leer(self, kind, target_id, personal_for=None):
        if not anulado:
            anulado.append(1)
            await sql_en_la_bd_de_test(
                "update invite_links set revoked_at = now() where id = :id", id=str(vivo.id)
            )
        return await original(self, kind, target_id, personal_for)

    monkeypatch.setattr(
        SQLAlchemyInviteLinkRepository, "find_live_for_target", anulado_antes_de_leer
    )
    nuevo = InviteLink.create(
        COMP, uuid.UUID(torneo["id"]), UserId(ana["user"]["id"]), ahora_utc_sin_zona()
    )

    async with _sesion() as sesion:
        guardado = await SQLAlchemyInviteLinkRepository(sesion).add_unless_one_is_live(nuevo)
        await sesion.commit()

    assert guardado.id == nuevo.id
    assert guardado.is_live


async def test_two_concurrent_notices_of_same_entry_ring_once(client, monkeypatch):
    """
    Given: dos publicaciones a la vez de «Bea se ha unido con tu enlace» para Ana (la
           primera ya ha mirado si Ana tenía el aviso y sigue sin confirmar)
    When: la segunda llega a mirarlo
    Then: espera el candado de Ana; al verlo publicado no vuelve a sonar: una sola
          alerta y un solo aviso (K7)
    """
    from src.config.configuracion_de_push import ConfiguracionDePush
    from src.config.settings import Settings
    from src.modules.social.application.dto.invite_link_joined_dto import (
        PublishInviteLinkJoinedRequestDTO,
    )
    from src.modules.social.application.use_cases.publish_invite_link_joined_use_case import (
        PublishInviteLinkJoinedUseCase,
    )
    from src.modules.social.infrastructure.adapters.causas_de_los_avisos_adapter import (
        SQLAlchemyCausasDeLosAvisos,
    )
    from src.modules.social.infrastructure.persistence.sqlalchemy.activity_event_repository import (
        SQLAlchemyActivityEventRepository,
    )
    from src.modules.user.infrastructure.persistence.sqlalchemy.push_outbox_repository import (
        SQLAlchemyPushOutboxRepository,
    )

    # Los avisos encendidos: si no, ni se guarda el token ni se encola nada
    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))
    ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
    set_auth_cookies(client, ana["cookies"])
    r = await client.put(
        "/api/v1/users/me/push-token", json={"platform": "IOS", "token": hexadecimal("k7")}
    )
    assert r.status_code < 300, r.text
    peticion = PublishInviteLinkJoinedRequestDTO(
        creator_id=ana["user"]["id"],
        player_id=bea["user"]["id"],
        target_kind="COMPETITION",
        target_id=uuid.uuid4(),
        target_name="Copa de Carreras",
    )
    original = SQLAlchemyActivityEventRepository.find_from_source
    lecturas: list[asyncio.Event] = []
    primera_sigue, primera_hecha = asyncio.Event(), asyncio.Event()
    primera_leyo = asyncio.Event()

    async def lee_y_para(self, source_id, types):
        leido = await original(self, source_id, types)
        lecturas.append(asyncio.Event())
        lecturas[-1].set()
        primera_leyo.set()
        # La primera se queda abierta tras leer; la segunda no sigue hasta que la
        # primera confirme (si leyó antes, borra el aviso ya publicado y suena otra vez)
        await (primera_sigue if len(lecturas) == 1 else primera_hecha).wait()
        return leido

    monkeypatch.setattr(SQLAlchemyActivityEventRepository, "find_from_source", lee_y_para)

    async def publica():
        async with _sesion() as sesion:
            buzon = SQLAlchemyPushOutboxRepository(sesion, SQLAlchemyCausasDeLosAvisos(sesion))
            caso = PublishInviteLinkJoinedUseCase(
                get_social_uow(sesion), get_uow(sesion), buzon=buzon
            )
            await caso.execute(peticion)

    async with _tareas() as tareas:
        primera = asyncio.create_task(publica())
        tareas.append(primera)
        await _al_punto(primera_leyo, primera)
        segunda = asyncio.create_task(publica())
        tareas.append(segunda)
        await _hasta_que_espere("SELECT pg_advisory_xact_lock%", lambda: len(lecturas) > 1)
        primera_sigue.set()
        await _junto(primera)
        primera_hecha.set()
        await _junto(segunda)

    alertas = await sql_en_la_bd_de_test(
        "select count(*) from push_outbox where user_id = :u and reason = 'INVITE_LINK_JOINED'",
        u=ana["user"]["id"],
    )
    assert alertas.scalar() == 1
    eventos = await sql_en_la_bd_de_test(
        "select count(*) from activity_events where user_id = :u and type = 'INVITE_LINK_JOINED'",
        u=ana["user"]["id"],
    )
    assert eventos.scalar() == 1


async def test_two_claiming_the_same_slot_at_once_only_one_gets_it(client, monkeypatch):
    """
    Given: la partida de Ana con el hueco de Juan y su enlace personal
    When: Bea entra con él y, con ella ya dentro de la partida bloqueada, Carla también
    Then: lo ocupa Bea; Carla espera a la fila del enlace y lo ve usado: ALREADY_USED (K8)
    """
    from src.modules.quick_match.application.use_cases import (
        claim_reserved_slot_use_case as caso,
    )

    ana, bea, carla = [await _persona(client, n) for n in ("Ana", "Bea", "Carla")]
    admin = await create_admin_user(
        client, f"kar_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Carrera"
    )
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(
            "/api/v1/quick-matches", json={"golf_course_id": campo, "scoring_format": "STABLEFORD"}
        )
    ).json()["id"]
    enlace = await _mio(ana, QM, partida, await _hueco(client, ana, partida, "Juan"))
    original = caso.bloquea_la_cuenta_activa
    llegadas: list[int] = []
    bea_dentro = asyncio.Event()

    async def bloquea_a_la_vez(usuarios, user_id, **kwargs):
        llegadas.append(1)
        if len(llegadas) == 1:
            bea_dentro.set()
            # Carla espera a la fila del enlace personal, que Bea tiene bloqueada
            await _hasta_que_espere("SELECT invite_links.%", lambda: len(llegadas) > 1)
        return await original(usuarios, user_id, **kwargs)

    monkeypatch.setattr(caso, "bloquea_la_cuenta_activa", bloquea_a_la_vez)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_entrar(bea, enlace.token))
        tareas.append(primera)
        await _al_punto(bea_dentro, primera)
        resultados = await _junto(primera, _entrar(carla, enlace.token), excepciones=True)

    assert resultados[0].already_in is False
    assert isinstance(resultados[1], InviteLinkNotAvailableError), resultados[1]
    assert resultados[1].reason is MotivoNoDisponible.ALREADY_USED
    dentro = await sql_en_la_bd_de_test(
        "select participants from quick_matches where id = :id", id=partida
    )
    usuarios = {p.get("user_id") for p in dentro.scalar()}
    assert bea["user"]["id"] in usuarios and carla["user"]["id"] not in usuarios


async def test_two_turning_approval_off_at_once_never_overfill(client, monkeypatch):
    """
    Given: un torneo de 3 plazas (Ana y 2 libres); Bea pidió entrar por un enlace ya
           sustituido (el nuevo conserva la aprobación), Carla y Dora por el nuevo
    When: Ana apaga la aprobación en el nuevo y, con una ya aprobada y el torneo bloqueado,
          también en el anulado
    Then: la segunda espera al bloqueo del torneo; entran Carla y Dora (las del nuevo) y
          Bea, la del anulado, ya no cabe: sigue pendiente, nunca de más (K9)
    """
    from src.modules.competition.application.use_cases import (
        approve_link_requests_use_case as caso,
    )

    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana, max_players=3)
    viejo = await _mio(ana, COMP, torneo["id"])
    await _aprobacion(ana, viejo.id, True)
    bea, carla, dora = [await _persona(client, n) for n in ("Bea", "Carla", "Dora")]
    assert (await _entrar(bea, viejo.token)).pending_approval is True
    nuevo = await _rotar(ana, viejo.id)
    for quien in (carla, dora):
        assert (await _entrar(quien, nuevo.token)).pending_approval is True
    original = caso.aprobar_la_inscripcion
    llego, sigue = asyncio.Event(), asyncio.Event()

    async def a_medias(*args, **kwargs):
        hecho = await original(*args, **kwargs)
        if not llego.is_set():
            llego.set()
            await sigue.wait()
        return hecho

    monkeypatch.setattr(caso, "aprobar_la_inscripcion", a_medias)

    async with _tareas() as vivas:
        primera = asyncio.create_task(_aprobacion(ana, nuevo.id, False))
        vivas.append(primera)
        await _al_punto(llego, primera)
        segunda = asyncio.create_task(_aprobacion(ana, viejo.id, False))
        vivas.append(segunda)
        # La sentencia sale cortada en pg_stat_activity: se ve hasta su FROM
        espero = await _hasta_que_espere("%FROM competitions%", segunda.done)
        sigue.set()
        await _junto(primera, segunda)

    estados = [
        (
            await sql_en_la_bd_de_test(
                "select status from enrollments where competition_id = :c and user_id = :u",
                c=torneo["id"],
                u=quien["user"]["id"],
            )
        ).scalar_one()
        for quien in (bea, carla, dora)
    ]
    assert espero is True
    assert estados == ["REQUESTED", "APPROVED", "APPROVED"]


async def test_bulk_failure_halfway_changes_nothing(client, monkeypatch):
    """
    Given: Bea y Carla pidieron entrar por el enlace con la aprobación encendida
    When: Ana la apaga y aprobar falla de forma imprevista tras aprobar a Bea
    Then: el error sube y no se queda a medias: el interruptor sigue encendido y las dos
          siguen pendientes (K10)
    """
    from src.modules.competition.application.use_cases import (
        approve_link_requests_use_case as caso,
    )

    ana = await _persona(client, "Ana")
    torneo = await _torneo(client, ana)
    enlace = await _mio(ana, COMP, torneo["id"])
    await _aprobacion(ana, enlace.id, True)
    quienes = [await _persona(client, n) for n in ("Bea", "Carla")]
    for quien in quienes:
        await _entrar(quien, enlace.token)
    original = caso.aprobar_la_inscripcion
    llamadas: list = []

    async def falla_en_la_segunda(*args, **kwargs):
        llamadas.append(1)
        if len(llamadas) == 2:
            raise RuntimeError("caída a medias")
        return await original(*args, **kwargs)

    monkeypatch.setattr(caso, "aprobar_la_inscripcion", falla_en_la_segunda)

    with pytest.raises(RuntimeError):
        await _aprobacion(ana, enlace.id, False)

    interruptor = (
        await sql_en_la_bd_de_test(
            "select requires_approval from invite_links where id = :i", i=str(enlace.id)
        )
    ).scalar_one()
    estados = [
        (
            await sql_en_la_bd_de_test(
                "select status from enrollments where competition_id = :c and user_id = :u",
                c=torneo["id"],
                u=quien["user"]["id"],
            )
        ).scalar_one()
        for quien in quienes
    ]
    assert interruptor is True
    assert estados == ["REQUESTED", "REQUESTED"]


async def test_joining_while_bulk_approving_waits_and_does_not_jump_the_queue(client, monkeypatch):
    """
    Given: un torneo de 2 plazas (Ana y 1 libre); Bea pidió entrar por el enlace
    When: Ana apaga la aprobación y, con Bea aprobándose (enlace y torneo bloqueados), Eva
          entra con el mismo enlace, ya sin aprobación
    Then: Eva espera al bloqueo del enlace; entra Bea, la más antigua, y a Eva le dice FULL
          (K11)
    """
    from src.modules.competition.application.use_cases import (
        approve_link_requests_use_case as caso,
    )

    ana, bea, eva = [await _persona(client, n) for n in ("Ana", "Bea", "Eva")]
    torneo = await _torneo(client, ana, max_players=2)
    enlace = await _mio(ana, COMP, torneo["id"])
    await _aprobacion(ana, enlace.id, True)
    await _entrar(bea, enlace.token)
    original = caso.aprobar_la_inscripcion
    llego, sigue = asyncio.Event(), asyncio.Event()

    async def a_medias(*args, **kwargs):
        hecho = await original(*args, **kwargs)
        llego.set()
        await sigue.wait()
        return hecho

    monkeypatch.setattr(caso, "aprobar_la_inscripcion", a_medias)

    async with _tareas() as vivas:
        apagar = asyncio.create_task(_aprobacion(ana, enlace.id, False))
        vivas.append(apagar)
        await _al_punto(llego, apagar)
        entra = asyncio.create_task(_entrar(eva, enlace.token))
        vivas.append(entra)
        espero = await _hasta_que_espere("%FROM invite_links%", entra.done)
        sigue.set()
        apagada, de_eva = await _junto(apagar, entra, excepciones=True)

    assert espero is True
    assert apagada.approved_count == 1
    assert isinstance(de_eva, InviteLinkNotAvailableError)
    assert de_eva.reason is MotivoNoDisponible.FULL


async def _partida_con_enlace(client, ana) -> tuple[str, object]:
    admin = await create_admin_user(
        client, f"kar_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Carrera"
    )
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(
            "/api/v1/quick-matches", json={"golf_course_id": campo, "scoring_format": "STABLEFORD"}
        )
    ).json()["id"]
    return partida, await _mio(ana, QM, partida, await _hueco(client, ana, partida, "Juan"))


@pytest.mark.parametrize("accion", ["rotar", "anular"])
async def test_rotating_or_revoking_while_someone_enters_waits_for_the_entry(
    client, monkeypatch, accion
):
    """
    Given: el enlace personal del hueco de Juan
    When: Bea entra y, con ella ya dentro (el enlace bloqueado y gastado), Ana saca otro o lo
          anula
    Then: Ana espera a la entrada y Bea entra; sacar otro da 404 (su hueco ya no está libre)
          sin anular nada; anular lo anula (K12)
    """
    from src.config.dependencies.enlaces import get_revoke_invite_link_use_case
    from src.modules.quick_match.application.use_cases import (
        claim_reserved_slot_use_case as caso,
    )

    ana, bea = [await _persona(client, n) for n in ("Ana", "Bea")]
    partida, enlace = await _partida_con_enlace(client, ana)
    original = caso.bloquea_la_cuenta_activa
    bea_dentro = asyncio.Event()
    ana_espera: list[bool] = []

    async def bloquea_esperando_a_ana(usuarios, user_id, **kwargs):
        bea_dentro.set()
        ana_espera.append(await _hasta_que_espere("SELECT invite_links.%", lambda: False))
        return await original(usuarios, user_id, **kwargs)

    monkeypatch.setattr(caso, "bloquea_la_cuenta_activa", bloquea_esperando_a_ana)

    async def de_ana():
        if accion == "rotar":
            return await _rotar(ana, enlace.id)
        async with _sesion() as sesion:
            return await get_revoke_invite_link_use_case(get_invite_link_uow(sesion)).execute(
                InviteLinkActionRequestDTO(user_id=ana["user"]["id"], link_id=enlace.id)
            )

    async with _tareas() as tareas:
        primera = asyncio.create_task(_entrar(bea, enlace.token))
        tareas.append(primera)
        await _al_punto(bea_dentro, primera)
        entrada, de_ana_ = await _junto(primera, de_ana(), excepciones=True)

    assert ana_espera == [True]
    assert entrada.already_in is False
    fila = (
        await sql_en_la_bd_de_test(
            "select revoked_at, used_by from invite_links where id = :id", id=str(enlace.id)
        )
    ).one()
    assert str(fila.used_by) == bea["user"]["id"]
    if accion == "rotar":
        assert isinstance(de_ana_, InviteLinkNotFoundError), de_ana_
        assert fila.revoked_at is None
    else:
        assert fila.revoked_at is not None
    dentro = await sql_en_la_bd_de_test(
        "select participants from quick_matches where id = :id", id=partida
    )
    assert bea["user"]["id"] in {p.get("user_id") for p in dentro.scalar()}


async def test_failing_to_save_the_spent_link_claims_nothing(client, monkeypatch):
    """
    Given: el enlace personal del hueco de Juan, y guardar el enlace gastado que falla
    When: Bea entra
    Then: falla, y ni el enlace queda gastado ni el hueco ocupado (K13)
    """
    ana, bea = [await _persona(client, n) for n in ("Ana", "Bea")]
    partida, enlace = await _partida_con_enlace(client, ana)

    async def falla(self, link):
        raise RuntimeError("la base se cae")

    monkeypatch.setattr(SQLAlchemyInviteLinkRepository, "update", falla)

    with pytest.raises(RuntimeError):
        await _entrar(bea, enlace.token)

    fila = (
        await sql_en_la_bd_de_test(
            "select used_at from invite_links where id = :id", id=str(enlace.id)
        )
    ).one()
    assert fila.used_at is None
    dentro = await sql_en_la_bd_de_test(
        "select participants from quick_matches where id = :id", id=partida
    )
    usuarios = {p.get("user_id") for p in dentro.scalar()}
    assert bea["user"]["id"] not in usuarios


def _solo_queda_ana(quitado, ana) -> None:
    """Quitar salió bien y solo quitó el hueco: en la partida queda Ana, nadie más."""
    assert not isinstance(quitado, Exception), quitado
    assert [(p.user_id, p.is_guest) for p in quitado.participants] == [
        (uuid.UUID(ana["user"]["id"]), False)
    ]


async def _quitar(persona, partida, participante):
    from src.config.dependencies.partida_rapida import get_remove_quick_match_participant_use_case
    from src.modules.quick_match.application.dto.quick_match_dto import (
        RemoveParticipantRequestDTO,
    )

    async with _sesion() as sesion:
        caso = get_remove_quick_match_participant_use_case(
            get_quick_match_uow(sesion), get_uow(sesion), sesion
        )
        return await caso.execute(
            RemoveParticipantRequestDTO(
                quick_match_id=partida,
                requester_id=persona["user"]["id"],
                target_participant_id=participante,
            )
        )


async def test_removing_the_slot_while_someone_enters_waits_without_deadlock(client, monkeypatch):
    """
    Given: el enlace personal del hueco de Juan
    When: Bea entra y, con ella ya dentro (enlace y partida bloqueados), Ana quita el hueco
    Then: Ana espera a la entrada (el enlace primero, como al entrar): Bea entra, y quitar
          ya no encuentra el hueco (un error del dominio, no un interbloqueo) (K14)
    """
    from src.modules.quick_match.application.use_cases import (
        claim_reserved_slot_use_case as caso,
    )
    from src.modules.quick_match.domain.exceptions.quick_match_violations import (
        NotQuickMatchParticipantViolation,
    )

    ana, bea = [await _persona(client, n) for n in ("Ana", "Bea")]
    partida, enlace = await _partida_con_enlace(client, ana)
    original = caso.bloquea_la_cuenta_activa
    bea_dentro = asyncio.Event()
    ana_espera: list[bool] = []

    async def bloquea_esperando_a_ana(usuarios, user_id, **kwargs):
        bea_dentro.set()
        ana_espera.append(await _hasta_que_espere("SELECT invite_links.%", lambda: False))
        return await original(usuarios, user_id, **kwargs)

    monkeypatch.setattr(caso, "bloquea_la_cuenta_activa", bloquea_esperando_a_ana)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_entrar(bea, enlace.token))
        tareas.append(primera)
        await _al_punto(bea_dentro, primera)
        entrada, quitar = await _junto(
            primera, _quitar(ana, partida, enlace.personal_for), excepciones=True
        )

    assert ana_espera == [True]
    assert entrada.already_in is False
    assert isinstance(quitar, NotQuickMatchParticipantViolation), quitar


async def test_entering_while_the_slot_is_being_removed_sees_it_revoked(client, monkeypatch):
    """
    Given: el enlace personal del hueco de Juan
    When: Ana quita el hueco y, con el enlace ya bloqueado por ella, Bea entra con él
    Then: Bea espera a que se quite y lo ve anulado: REVOKED (K14)
    """
    from src.modules.invite_link.infrastructure.adapters import enlaces_de_los_huecos_adapter as ad

    ana, bea = [await _persona(client, n) for n in ("Ana", "Bea")]
    partida, enlace = await _partida_con_enlace(client, ana)
    ana_dentro = asyncio.Event()
    bea_espera: list[bool] = []

    anula_original = ad.EnlacesDeLosHuecosAdapter.anula_el_del_hueco

    async def anula_esperando_a_bea(self, quick_match_id, participant_id):
        ana_dentro.set()
        bea_espera.append(await _hasta_que_espere("SELECT invite_links.%", lambda: False))
        return await anula_original(self, quick_match_id, participant_id)

    monkeypatch.setattr(ad.EnlacesDeLosHuecosAdapter, "anula_el_del_hueco", anula_esperando_a_bea)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_quitar(ana, partida, enlace.personal_for))
        tareas.append(primera)
        await _al_punto(ana_dentro, primera)
        quitado, entrada = await _junto(primera, _entrar(bea, enlace.token), excepciones=True)

    assert bea_espera == [True]
    _solo_queda_ana(quitado, ana)
    assert isinstance(entrada, InviteLinkNotAvailableError), entrada
    assert entrada.reason is MotivoNoDisponible.REVOKED


async def test_asking_the_link_while_removing_the_slot_waits_and_rereads(client, monkeypatch):
    """
    Given: el hueco de Juan, sin enlace todavía
    When: Ana lo quita y, con el destino ya bloqueado por quitar, pide su enlace en otra
          petición
    Then: pedirlo espera al destino, relee el hueco (ya quitado) y da 404: no queda ningún
          enlace vivo de un hueco quitado (K15)
    """
    from src.modules.invite_link.infrastructure.adapters import enlaces_de_los_huecos_adapter as ad

    ana = await _persona(client, "Ana")
    admin = await create_admin_user(
        client, f"kar_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Carrera"
    )
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(
            "/api/v1/quick-matches", json={"golf_course_id": campo, "scoring_format": "STABLEFORD"}
        )
    ).json()["id"]
    hueco = await _hueco(client, ana, partida, "Juan")
    quitando = asyncio.Event()
    pedir: list[asyncio.Task] = []
    espero: list[bool] = []
    anula_original = ad.EnlacesDeLosHuecosAdapter.anula_el_del_hueco

    async def anula_mientras_lo_piden(self, quick_match_id, participant_id):
        quitando.set()
        espero.append(
            await _hasta_que_espere(
                "SELECT pg_advisory_xact_lock%", lambda: bool(pedir) and pedir[0].done()
            )
        )
        return await anula_original(self, quick_match_id, participant_id)

    monkeypatch.setattr(ad.EnlacesDeLosHuecosAdapter, "anula_el_del_hueco", anula_mientras_lo_piden)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_quitar(ana, partida, hueco))
        tareas.append(primera)
        await _al_punto(quitando, primera)
        pedir.append(asyncio.create_task(_mio(ana, QM, partida, hueco)))
        tareas.append(pedir[0])
        quitado, pedido = await _junto(primera, pedir[0], excepciones=True)

    assert espero == [True]
    _solo_queda_ana(quitado, ana)
    assert isinstance(pedido, InviteLinkNotFoundError), pedido
    vivos = await sql_en_la_bd_de_test(
        "select count(*) from invite_links where parent_target_id = :m and revoked_at is null",
        m=partida,
    )
    assert vivos.scalar() == 0


async def test_removing_the_slot_while_its_link_is_being_created_revokes_it(client, monkeypatch):
    """
    Given: el hueco de Juan, sin enlace todavía
    When: Ana pide su enlace y, ya releído el hueco con el destino bloqueado (antes de
          crearlo), lo quita en otra petición
    Then: quitar espera al destino (leer el campo no suelta el bloqueo), y anula el enlace
          recién creado: no queda ninguno vivo de un hueco quitado (K16)
    """
    from src.modules.invite_link.application.use_cases import get_my_invite_link_use_case as caso

    ana = await _persona(client, "Ana")
    admin = await create_admin_user(
        client, f"kar_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Carrera"
    )
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(
            "/api/v1/quick-matches", json={"golf_course_id": campo, "scoring_format": "STABLEFORD"}
        )
    ).json()["id"]
    hueco = await _hueco(client, ana, partida, "Juan")
    releido = asyncio.Event()
    quitar: list[asyncio.Task] = []
    espero: list[bool] = []
    original = caso.comprueba_el_presupuesto

    async def presupuesto_mientras_lo_quitan(repo, user_id, ahora):
        releido.set()
        espero.append(
            await _hasta_que_espere(
                "SELECT pg_advisory_xact_lock%", lambda: bool(quitar) and quitar[0].done()
            )
        )
        return await original(repo, user_id, ahora)

    monkeypatch.setattr(caso, "comprueba_el_presupuesto", presupuesto_mientras_lo_quitan)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_mio(ana, QM, partida, hueco))
        tareas.append(primera)
        await _al_punto(releido, primera)
        quitar.append(asyncio.create_task(_quitar(ana, partida, hueco)))
        tareas.append(quitar[0])
        enlace, _ = await _junto(primera, quitar[0])

    assert espero == [True]
    assert str(enlace.personal_for) == hueco
    vivos = await sql_en_la_bd_de_test(
        "select count(*) from invite_links where parent_target_id = :m and revoked_at is null",
        m=partida,
    )
    assert vivos.scalar() == 0


async def test_rotating_from_an_old_link_while_someone_enters_with_the_live_one(
    client, monkeypatch
):
    """
    Given: el hueco de Juan con un enlace anulado (el primero) y el vivo (el segundo)
    When: Bea entra con el vivo y, con ella dentro, Ana saca otro desde el primero
    Then: Ana espera al vivo, relee el hueco (ya ocupado) y da 404 sin anular nada (K17)
    """
    from src.modules.quick_match.application.use_cases import (
        claim_reserved_slot_use_case as caso,
    )

    ana, bea = [await _persona(client, n) for n in ("Ana", "Bea")]
    _, primero = await _partida_con_enlace(client, ana)
    vivo = await _rotar(ana, primero.id)
    original = caso.bloquea_la_cuenta_activa
    bea_dentro = asyncio.Event()
    ana_espera: list[bool] = []

    async def bloquea_esperando_a_ana(usuarios, user_id, **kwargs):
        bea_dentro.set()
        ana_espera.append(await _hasta_que_espere("SELECT invite_links.%", lambda: False))
        return await original(usuarios, user_id, **kwargs)

    monkeypatch.setattr(caso, "bloquea_la_cuenta_activa", bloquea_esperando_a_ana)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_entrar(bea, vivo.token))
        tareas.append(primera)
        await _al_punto(bea_dentro, primera)
        entrada, otro = await _junto(primera, _rotar(ana, primero.id), excepciones=True)

    assert ana_espera == [True]
    assert entrada.already_in is False
    assert isinstance(otro, InviteLinkNotFoundError), otro
    fila = (
        await sql_en_la_bd_de_test(
            "select revoked_at, used_by from invite_links where id = :id", id=str(vivo.id)
        )
    ).one()
    assert fila.revoked_at is None and str(fila.used_by) == bea["user"]["id"]


async def test_a_double_tap_enters_once_and_then_is_already_in(client, monkeypatch):
    """
    Given: el enlace personal del hueco de Juan
    When: Bea entra dos veces a la vez (doble pulsación)
    Then: la primera entra; la segunda espera al enlace, lo ve gastado por ella con ella ya
          dentro (releído sin confirmar) y da `already_in` (K18)
    """
    from src.modules.quick_match.application.use_cases import (
        claim_reserved_slot_use_case as caso,
    )

    bea = await _persona(client, "Bea")
    ana = await _persona(client, "Ana")
    _, enlace = await _partida_con_enlace(client, ana)
    original = caso.bloquea_la_cuenta_activa
    llegadas: list[int] = []
    bea_dentro = asyncio.Event()

    async def bloquea_a_la_vez(usuarios, user_id, **kwargs):
        llegadas.append(1)
        if len(llegadas) == 1:
            bea_dentro.set()
            await _hasta_que_espere("SELECT invite_links.%", lambda: len(llegadas) > 1)
        return await original(usuarios, user_id, **kwargs)

    monkeypatch.setattr(caso, "bloquea_la_cuenta_activa", bloquea_a_la_vez)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_entrar(bea, enlace.token))
        tareas.append(primera)
        await _al_punto(bea_dentro, primera)
        resultados = await _junto(primera, _entrar(bea, enlace.token), excepciones=True)

    assert resultados[0].already_in is False
    assert not isinstance(resultados[1], Exception), resultados[1]
    assert resultados[1].already_in is True


async def test_failing_to_save_the_slot_after_spending_the_link_leaves_nothing(client, monkeypatch):
    """
    Given: el enlace personal del hueco de Juan, y guardar la partida que falla
    When: Bea entra (el enlace ya va gastado y volcado), y luego, sin el fallo, otra vez
    Then: desde otra sesión, el enlace sin gastar y el hueco libre; al reintentar, entra (K19)
    """
    from src.modules.quick_match.infrastructure.persistence.sqlalchemy.quick_match_repository import (
        SQLAlchemyQuickMatchRepository,
    )

    ana, bea = [await _persona(client, n) for n in ("Ana", "Bea")]
    partida, enlace = await _partida_con_enlace(client, ana)
    original = SQLAlchemyQuickMatchRepository.update

    async def falla(self, quick_match):
        raise RuntimeError("la base se cae")

    monkeypatch.setattr(SQLAlchemyQuickMatchRepository, "update", falla)
    with pytest.raises(RuntimeError):
        await _entrar(bea, enlace.token)

    fila = (
        await sql_en_la_bd_de_test(
            "select used_at from invite_links where id = :id", id=str(enlace.id)
        )
    ).one()
    dentro = await sql_en_la_bd_de_test(
        "select participants from quick_matches where id = :id", id=partida
    )
    assert fila.used_at is None
    assert bea["user"]["id"] not in {p.get("user_id") for p in dentro.scalar()}

    monkeypatch.setattr(SQLAlchemyQuickMatchRepository, "update", original)
    otra_vez = await _entrar(bea, enlace.token)

    assert otra_vez.already_in is False


async def _invitacion_personal(client, ana) -> tuple[dict, str]:
    """Un torneo de Ana con una invitación personal (por WhatsApp) pendiente."""
    torneo = await _torneo(client, ana)
    set_auth_cookies(client, ana["cookies"])
    r = await client.post(
        f"/api/v1/competitions/{torneo['id']}/invitations/personal", json={"invitee_name": "Juan"}
    )
    assert r.status_code == 201, r.text
    return torneo, r.json()["id"]


async def _retirar(persona, invitacion):
    from src.config.dependencies.enlaces import get_cancel_invitation_use_case

    async with _sesion() as sesion:
        caso = get_cancel_invitation_use_case(
            get_competition_uow(sesion), None, get_uow(sesion), SIN_AVISOS, sesion
        )
        return await caso.execute(uuid.UUID(invitacion), uuid.UUID(persona["user"]["id"]))


async def _vivos_de(invitacion) -> int:
    fila = await sql_en_la_bd_de_test(
        "select count(*) from invite_links where target_id = :i and revoked_at is null",
        i=invitacion,
    )
    return fila.scalar()


async def test_get_link_while_cancelling_the_invitation_leaves_no_live_link(client, monkeypatch):
    """
    K20. Given: la invitación personal de «Juan», sin enlace todavía
    When: Ana pide su enlace y, ya releída la invitación con el destino bloqueado (antes de
          crearlo), la retira en otra petición
    Then: retirarla espera al destino (leer la ficha del torneo no confirma ni suelta el
          bloqueo) y anula el enlace recién creado: no queda ninguno vivo de una retirada
    """
    from src.modules.invite_link.application.use_cases import get_my_invite_link_use_case as caso

    ana = await _persona(client, "Ana")
    torneo, invitacion = await _invitacion_personal(client, ana)
    releida = asyncio.Event()
    retirar: list[asyncio.Task] = []
    espero: list[bool] = []
    original = caso.comprueba_el_presupuesto

    async def presupuesto_mientras_la_retiran(repo, user_id, ahora):
        releida.set()
        espero.append(
            await _hasta_que_espere(
                "SELECT pg_advisory_xact_lock%", lambda: bool(retirar) and retirar[0].done()
            )
        )
        return await original(repo, user_id, ahora)

    monkeypatch.setattr(caso, "comprueba_el_presupuesto", presupuesto_mientras_la_retiran)

    async with _tareas() as tareas:
        primera = asyncio.create_task(_mio(ana, COMP, torneo["id"], invitacion))
        tareas.append(primera)
        await _al_punto(releida, primera)
        retirar.append(asyncio.create_task(_retirar(ana, invitacion)))
        tareas.append(retirar[0])
        enlace, _ = await _junto(primera, retirar[0])

    assert espero == [True]
    assert str(enlace.personal_for) == invitacion
    assert await _vivos_de(invitacion) == 0


async def test_cancel_while_asking_the_link_waits_and_gives_404(client, monkeypatch):
    """
    K21. Given: la invitación personal de «Juan», sin enlace todavía
    When: Ana la retira y, con el destino ya bloqueado por retirarla, pide su enlace en otra
          petición
    Then: pedirlo espera al destino, relee la invitación (ya retirada) y da 404: ningún
          enlace vivo de una retirada
    """
    from src.modules.invite_link.infrastructure.adapters import (
        enlaces_de_las_invitaciones_adapter as ad,
    )

    ana = await _persona(client, "Ana")
    torneo, invitacion = await _invitacion_personal(client, ana)
    retirando = asyncio.Event()
    pedir: list[asyncio.Task] = []
    espero: list[bool] = []
    anula_original = ad.EnlacesDeLasInvitacionesAdapter.anula_el_de_la_invitacion

    async def anula_mientras_lo_piden(self, competition_id, invitation_id):
        retirando.set()
        espero.append(
            await _hasta_que_espere(
                "SELECT pg_advisory_xact_lock%", lambda: bool(pedir) and pedir[0].done()
            )
        )
        return await anula_original(self, competition_id, invitation_id)

    monkeypatch.setattr(
        ad.EnlacesDeLasInvitacionesAdapter, "anula_el_de_la_invitacion", anula_mientras_lo_piden
    )

    async with _tareas() as tareas:
        primera = asyncio.create_task(_retirar(ana, invitacion))
        tareas.append(primera)
        await _al_punto(retirando, primera)
        pedir.append(asyncio.create_task(_mio(ana, COMP, torneo["id"], invitacion)))
        tareas.append(pedir[0])
        retirada, pedido = await _junto(primera, pedir[0], excepciones=True)

    assert espero == [True]
    assert not isinstance(retirada, Exception), retirada
    assert isinstance(pedido, InviteLinkNotFoundError), pedido
    assert await _vivos_de(invitacion) == 0


async def test_join_while_cancelling_the_invitation_waits_and_is_revoked(client, monkeypatch):
    """
    K22. Given: la invitación personal de «Juan», con su enlace
    When: Ana la retira y, con el torneo ya bloqueado (antes de anular el enlace), Juan
          entra con él
    Then: sin interbloqueo ni 500: retirarla bloqueó antes la fila del enlace, así que
          entrar espera, y luego lo ve anulado (REVOKED); la invitación, retirada
    """
    from src.modules.invite_link.infrastructure.adapters import (
        enlaces_de_las_invitaciones_adapter as ad,
    )

    ana, juan = await _persona(client, "Ana"), await _persona(client, "Juan")
    torneo, invitacion = await _invitacion_personal(client, ana)
    enlace = await _mio(ana, COMP, torneo["id"], invitacion)
    retirando = asyncio.Event()
    entrar: list[asyncio.Task] = []
    espero: list[bool] = []
    anula_original = ad.EnlacesDeLasInvitacionesAdapter.anula_el_de_la_invitacion

    async def anula_mientras_entra(self, competition_id, invitation_id):
        retirando.set()
        espero.append(
            await _hasta_que_espere(
                "SELECT invite_links.%", lambda: bool(entrar) and entrar[0].done()
            )
        )
        return await anula_original(self, competition_id, invitation_id)

    monkeypatch.setattr(
        ad.EnlacesDeLasInvitacionesAdapter, "anula_el_de_la_invitacion", anula_mientras_entra
    )

    async with _tareas() as tareas:
        primera = asyncio.create_task(_retirar(ana, invitacion))
        tareas.append(primera)
        await _al_punto(retirando, primera)
        entrar.append(asyncio.create_task(_entrar(juan, enlace.token)))
        tareas.append(entrar[0])
        retirada, entrada = await _junto(primera, entrar[0], excepciones=True)

    assert espero == [True]
    assert not isinstance(retirada, Exception), retirada
    assert isinstance(entrada, InviteLinkNotAvailableError), entrada
    assert entrada.reason is MotivoNoDisponible.REVOKED
    estado = await sql_en_la_bd_de_test(
        "select status from invitations where id = :i", i=invitacion
    )
    assert estado.scalar() == "CANCELLED"


async def _del_asistente_con_sitio(client, ana) -> tuple[str, str, str]:
    """Una partida del asistente sin empezar (Stableford) con un sitio de WhatsApp."""
    admin = await create_admin_user(
        client, f"kar_adm_{uuid.uuid4().hex[:6]}@test.com", CLAVE, "Admin", "Carrera"
    )
    campo = await _create_approved_golf_course(client, admin, ana)
    set_auth_cookies(client, ana["cookies"])
    partida = (
        await client.post(
            "/api/v1/quick-matches",
            json={"golf_course_id": campo, "scoring_format": "STABLEFORD", "from_wizard": True},
        )
    ).json()["id"]
    return partida, campo, await _hueco(client, ana, partida, "Bea")


def _pausa_al_ocupar(monkeypatch, dentro: asyncio.Event, otro: list, patron: str, espero: list):
    """Quien entra con el enlace, ya con la partida bloqueada, espera a que el otro espere."""
    from src.modules.quick_match.application.use_cases import (
        claim_reserved_slot_use_case as caso,
    )

    original = caso.bloquea_la_cuenta_activa

    async def bloquea_esperando(usuarios, user_id, **kwargs):
        dentro.set()
        espero.append(await _hasta_que_espere(patron, lambda: bool(otro) and otro[0].done()))
        return await original(usuarios, user_id, **kwargs)

    monkeypatch.setattr(caso, "bloquea_la_cuenta_activa", bloquea_esperando)


async def test_start_wizard_match_while_friend_joins_no_deadlock(client, monkeypatch):
    """
    K23. Given la partida del asistente de Ana con un sitio, y Bea, amiga de Ana
    When: Bea entra con el enlace del sitio y, con la partida ya bloqueada por ella, Ana la
          inicia con Bea como amiga
    Then: sin interbloqueo: iniciar espera a la partida; Bea ya está dentro y no se repite;
          en juego con Ana y Bea
    """
    from src.config.dependencies.partida_rapida import get_create_and_start_quick_match_use_case
    from src.modules.quick_match.application.dto.quick_match_dto import (
        CreateAndStartQuickMatchRequestDTO,
    )
    from tests.integration.api.v1.test_quick_match_endpoints import _make_friends

    ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
    await _make_friends(client, ana, bea)
    partida, campo, sitio = await _del_asistente_con_sitio(client, ana)
    enlace = await _mio(ana, QM, partida, sitio)
    dentro, iniciar, espero = asyncio.Event(), [], []
    _pausa_al_ocupar(monkeypatch, dentro, iniciar, "SELECT quick_matches.%", espero)

    async def _inicia():
        async with _sesion() as sesion:
            caso = get_create_and_start_quick_match_use_case(
                get_quick_match_uow(sesion),
                get_golf_course_uow(sesion),
                get_social_uow(sesion),
                get_uow(sesion),
                SIN_AVISOS,
            )
            return await caso.execute(
                CreateAndStartQuickMatchRequestDTO(
                    quick_match_id=partida,
                    creator_id=ana["user"]["id"],
                    golf_course_id=campo,
                    scoring_format="STABLEFORD",
                    participants=[{"kind": "FRIEND", "friend_user_id": bea["user"]["id"]}],
                    scorer_user_ids=[ana["user"]["id"]],
                )
            )

    async with _tareas() as tareas:
        entra = asyncio.create_task(_entrar(bea, enlace.token))
        tareas.append(entra)
        await _al_punto(dentro, entra)
        iniciar.append(asyncio.create_task(_inicia()))
        tareas.append(iniciar[0])
        entrada, iniciada = await _junto(entra, iniciar[0])

    assert espero == [True]
    assert entrada.already_in is False
    assert iniciada.quick_match.status == "IN_PROGRESS"
    cuentas = [p.user_id for p in iniciada.quick_match.participants if p.user_id is not None]
    assert sorted(str(c) for c in cuentas) == sorted([ana["user"]["id"], bea["user"]["id"]])


async def test_cancel_wizard_while_someone_joins_waits_then_deletes(client, monkeypatch):
    """
    K24. Given la partida del asistente de Ana con un sitio y su enlace
    When: Bea entra con él y, con su fila bloqueada, Ana cancela el asistente (DELETE)
    Then: borrar espera a la fila del enlace; Bea entra y después se borra todo, con el
          enlace anulado; sin interbloqueo
    """
    from src.modules.invite_link.infrastructure.adapters.enlaces_de_los_huecos_adapter import (
        EnlacesDeLosHuecosAdapter,
    )
    from src.modules.invite_link.infrastructure.persistence.sqlalchemy.invite_link_unit_of_work import (
        SQLAlchemyInviteLinkUnitOfWork,
    )
    from src.modules.quick_match.application.dto.quick_match_dto import (
        DeletePendingQuickMatchRequestDTO,
    )
    from src.modules.quick_match.application.ports.quick_match_activity_interface import (
        SIN_ACTIVIDAD,
    )
    from src.modules.quick_match.application.use_cases.delete_pending_quick_match_use_case import (
        DeletePendingQuickMatchUseCase,
    )

    ana, bea = await _persona(client, "Ana"), await _persona(client, "Bea")
    partida, _, sitio = await _del_asistente_con_sitio(client, ana)
    enlace = await _mio(ana, QM, partida, sitio)
    dentro, borrar, espero = asyncio.Event(), [], []
    _pausa_al_ocupar(monkeypatch, dentro, borrar, "SELECT invite_links.%", espero)

    async def _borra():
        async with _sesion() as sesion:
            caso = DeletePendingQuickMatchUseCase(
                get_quick_match_uow(sesion),
                EnlacesDeLosHuecosAdapter(SQLAlchemyInviteLinkUnitOfWork(sesion)),
                SIN_ACTIVIDAD,
                SIN_AVISOS,
            )
            return await caso.execute(
                DeletePendingQuickMatchRequestDTO(
                    quick_match_id=partida, requester_id=ana["user"]["id"]
                )
            )

    async with _tareas() as tareas:
        entra = asyncio.create_task(_entrar(bea, enlace.token))
        tareas.append(entra)
        await _al_punto(dentro, entra)
        borrar.append(asyncio.create_task(_borra()))
        tareas.append(borrar[0])
        entrada, _ = await _junto(entra, borrar[0])

    assert espero == [True]
    assert entrada.already_in is False
    queda = await sql_en_la_bd_de_test(
        "select count(*) from quick_matches where id = :m", m=partida
    )
    assert queda.scalar() == 0
    vivos = await sql_en_la_bd_de_test(
        "select count(*) from invite_links where parent_target_id = :m and revoked_at is null",
        m=partida,
    )
    assert vivos.scalar() == 0
