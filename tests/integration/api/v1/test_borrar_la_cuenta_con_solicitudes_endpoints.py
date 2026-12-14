"""
Borrar la propia cuenta con solicitudes pendientes (decisión del dueño, 11 dic 2026; ADR-059 y
ADR-066): se retiran solas, releídas con su fila bloqueada, con el número del organizador
y sin sus avisos «pide entrar»; las carreras con aprobar y rechazar, y las otras vías del
borrado (admin, Apple y su repaso diario).
"""

import pytest
from httpx import AsyncClient

from main import app
from src.config.dependencies import get_buzon_de_la_app
from tests.conftest import (
    create_authenticated_user,
    set_auth_cookies,
    sql_en_la_bd_de_test as _sql,
)
from tests.integration.api.v1.test_borrar_la_propia_cuenta_endpoints import (
    BORRAR,
    CLAVE,
    _Buzon,
    _csrf,
    _fila,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
def buzon():
    """El buzón de la app, de mentira: el aviso de cuenta borrada no sale (como el original)."""
    buzon = _Buzon()
    app.dependency_overrides[get_buzon_de_la_app] = lambda: buzon
    yield buzon
    app.dependency_overrides.pop(get_buzon_de_la_app, None)


async def test_borrar_con_una_solicitud_pendiente_la_retira_y_la_borra(client: AsyncClient, buzon):
    """
    Given: Ana pidió entrar en el torneo privado de Luis por su enlace, que pide aprobar
           cada entrada (REQUESTED), sin nada más en juego
    When: Ana borra su cuenta con su contraseña
    Then: Se borra (anonimizada) y su solicitud queda retirada (CANCELLED): ya no la retiene
          (decisión del dueño, 11 dic 2026)
    """
    from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import (
        ENLACES,
        _enlace,
        _entra,
        _torneo,
    )

    luis = await create_authenticated_user(
        client, "borra_sol_luis@example.com", CLAVE, "Luis", "Org"
    )
    torneo = await _torneo(client, luis)
    enlace = await _enlace(client, luis, "COMPETITION", torneo["id"])
    set_auth_cookies(client, luis["cookies"])
    encendida = await client.post(
        f"{ENLACES}/{enlace['id']}/approval", json={"requires_approval": True}
    )
    assert encendida.status_code == 200, encendida.text
    ana = await create_authenticated_user(client, "borra_sol_ana@example.com", CLAVE, "Ana", "Pide")
    assert (await _entra(client, ana, enlace["token"])).json()["pending_approval"] is True
    set_auth_cookies(client, ana["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code in (200, 204), r.text
    assert (await _fila(ana["user"]["id"])).is_active is False
    estado = await _sql(
        "select status from enrollments where competition_id = :c and user_id = :u",
        c=torneo["id"],
        u=ana["user"]["id"],
    )
    assert estado.scalar() == "CANCELLED"


async def _solicitud_de(client, luis, ana) -> tuple[dict, dict]:
    """El torneo privado de Luis y la solicitud de Ana por su enlace con aprobación."""
    from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import (
        ENLACES,
        _enlace,
        _entra,
        _torneo,
    )

    torneo = await _torneo(client, luis)
    enlace = await _enlace(client, luis, "COMPETITION", torneo["id"])
    set_auth_cookies(client, luis["cookies"])
    encendida = await client.post(
        f"{ENLACES}/{enlace['id']}/approval", json={"requires_approval": True}
    )
    assert encendida.status_code == 200, encendida.text
    assert (await _entra(client, ana, enlace["token"])).json()["pending_approval"] is True
    return torneo, enlace


async def test_borrar_mientras_le_aprueban_la_solicitud_da_409_enrolled(
    client: AsyncClient, buzon, monkeypatch
):
    """
    Given: Ana con su solicitud pendiente en el torneo de Luis
    When: Ana borra su cuenta y, justo después de mirar lo que la retiene, Luis la aprueba
    Then: 409 con el torneo y «enrolled»: la solicitud se relee con su fila bloqueada;
          Ana sigue igual e inscrita
    """
    from src.modules.user.application.services.actividad_de_la_cuenta import (
        ActividadDeLaCuenta,
    )

    luis = await create_authenticated_user(
        client, "borra_carr_luis@example.com", CLAVE, "Luis", "Org"
    )
    ana = await create_authenticated_user(
        client, "borra_carr_ana@example.com", CLAVE, "Ana", "Pide"
    )
    torneo, _enlace = await _solicitud_de(client, luis, ana)
    original = ActividadDeLaCuenta.lo_que_la_retiene
    llamadas: list = []

    async def y_la_aprueban(self, user_id):
        retiene = await original(self, user_id)
        if not llamadas:
            await _sql(
                "update enrollments set status = 'APPROVED' "
                "where competition_id = :c and user_id = :u",
                c=torneo["id"],
                u=ana["user"]["id"],
            )
        llamadas.append(1)
        return retiene

    monkeypatch.setattr(ActividadDeLaCuenta, "lo_que_la_retiene", y_la_aprueban)
    set_auth_cookies(client, ana["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 409, r.text
    [bloqueo] = r.json()["blocking"]
    assert (bloqueo["id"], bloqueo["role"]) == (torneo["id"], "enrolled")
    assert (await _fila(ana["user"]["id"])).is_active is True


async def test_borrar_con_una_solicitud_refresca_el_numero_del_organizador(
    client: AsyncClient, buzon, monkeypatch
):
    """
    Given: Luis con móvil; Ana con su solicitud pendiente en su torneo
    When: Ana borra su cuenta
    Then: El número del icono de Luis, encolado (una solicitud menos)
    """
    from src.config.configuracion_de_push import ConfiguracionDePush
    from src.config.settings import Settings
    from tests.integration.api.v1.test_huecos_reservados_endpoints import _con_token

    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))
    luis = await create_authenticated_user(
        client, "borra_num_luis@example.com", CLAVE, "Luis", "Org"
    )
    ana = await create_authenticated_user(client, "borra_num_ana@example.com", CLAVE, "Ana", "Pide")
    await _con_token(client, luis)
    await _solicitud_de(client, luis, ana)
    await _sql("delete from push_outbox where user_id = :u", u=luis["user"]["id"])
    set_auth_cookies(client, ana["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code in (200, 204), r.text
    numeros = await _sql(
        "select count(*) from push_outbox where user_id = :u and kind = 'BADGE'",
        u=luis["user"]["id"],
    )
    assert numeros.scalar() == 1


async def test_borrar_si_la_aprueban_entre_leerla_y_bloquearla_da_409(
    client: AsyncClient, buzon, monkeypatch
):
    """
    Given: Ana con su solicitud pendiente en el torneo de Luis
    When: Ana borra su cuenta y Luis la aprueba justo después de leerla y antes de bloquear
          su fila
    Then: 409 «enrolled»: la relectura con la fila bloqueada ve la aprobación
    """
    from src.modules.competition.infrastructure.persistence.sqlalchemy.enrollment_repository import (
        SQLAlchemyEnrollmentRepository,
    )

    luis = await create_authenticated_user(
        client, "borra_entre_luis@example.com", CLAVE, "Luis", "Org"
    )
    ana = await create_authenticated_user(
        client, "borra_entre_ana@example.com", CLAVE, "Ana", "Pide"
    )
    torneo, _enlace = await _solicitud_de(client, luis, ana)
    original = SQLAlchemyEnrollmentRepository.find_by_user_and_competition
    llamadas: list = []

    async def y_la_aprueban(self, user_id, competition_id):
        leida = await original(self, user_id, competition_id)
        if leida is not None and str(user_id.value) == ana["user"]["id"] and not llamadas:
            llamadas.append(1)
            await _sql(
                "update enrollments set status = 'APPROVED' "
                "where competition_id = :c and user_id = :u",
                c=torneo["id"],
                u=ana["user"]["id"],
            )
        return leida

    set_auth_cookies(client, ana["cookies"])
    monkeypatch.setattr(
        SQLAlchemyEnrollmentRepository, "find_by_user_and_competition", y_la_aprueban
    )

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 409, r.text
    assert r.json()["blocking"][0]["role"] == "enrolled"


async def test_el_repaso_de_borrados_de_apple_retira_y_refresca_el_numero(
    client: AsyncClient, buzon, monkeypatch
):
    """
    Given: Luis con móvil; Ana, solo de Apple y con su borrado pendiente (lo pidió Apple),
           con su solicitud pendiente en el torneo de Luis
    When: El repaso de los borrados pendientes de Apple la borra (fuera de una petición)
    Then: Ana anonimizada, su solicitud retirada y el número de Luis encolado
    """
    import contextlib

    from main import app
    from src.config.configuracion_de_push import ConfiguracionDePush
    from src.config.dependencies import borrado_por_apple_en_sesiones_propias, get_db_session
    from src.config.settings import Settings
    from src.modules.user.infrastructure.persistence.sqlalchemy.unit_of_work import (
        SQLAlchemyUnitOfWork,
    )
    from tests.integration.api.v1.test_huecos_reservados_endpoints import _con_token

    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))
    luis = await create_authenticated_user(
        client, "borra_apple_luis@example.com", CLAVE, "Luis", "Org"
    )
    ana = await create_authenticated_user(
        client, "borra_apple_ana@example.com", CLAVE, "Ana", "Apple"
    )
    await _con_token(client, luis)
    torneo, _enlace = await _solicitud_de(client, luis, ana)
    await _sql(
        "update users set password = null, apple_deletion_requested_at = now() where id = :u",
        u=ana["user"]["id"],
    )
    await _sql("delete from push_outbox where user_id = :u", u=luis["user"]["id"])

    @contextlib.asynccontextmanager
    async def _sesion():
        async with contextlib.aclosing(app.dependency_overrides[get_db_session]()) as sesiones:
            async for sesion in sesiones:
                yield sesion
                return

    async with _sesion() as sesion, _sesion() as actividad, _sesion() as revocaciones:
        borrado = borrado_por_apple_en_sesiones_propias(sesion, actividad, revocaciones)
        repaso = await borrado.borra_las_pendientes(SQLAlchemyUnitOfWork(sesion))

    assert repaso.borradas == 1
    assert (await _fila(ana["user"]["id"])).is_active is False
    estado = await _sql(
        "select status from enrollments where competition_id = :c and user_id = :u",
        c=torneo["id"],
        u=ana["user"]["id"],
    )
    assert estado.scalar() == "CANCELLED"
    numeros = await _sql(
        "select count(*) from push_outbox where user_id = :u and kind = 'BADGE'",
        u=luis["user"]["id"],
    )
    assert numeros.scalar() == 1


async def test_borrar_si_la_rechazan_entre_leerla_y_bloquearla_la_borra(
    client: AsyncClient, buzon, monkeypatch
):
    """
    Given: Ana con su solicitud pendiente en el torneo de Luis
    When: Ana borra su cuenta y Luis la rechaza justo después de leerla y antes de bloquear
          su fila
    Then: Se borra: una solicitud ya cerrada no la retiene (nunca un 409 sin nada); la
          solicitud se queda rechazada
    """
    from src.modules.competition.infrastructure.persistence.sqlalchemy.enrollment_repository import (
        SQLAlchemyEnrollmentRepository,
    )

    luis = await create_authenticated_user(
        client, "borra_rech_luis@example.com", CLAVE, "Luis", "Org"
    )
    ana = await create_authenticated_user(
        client, "borra_rech_ana@example.com", CLAVE, "Ana", "Pide"
    )
    torneo, _enlace = await _solicitud_de(client, luis, ana)
    original = SQLAlchemyEnrollmentRepository.find_by_user_and_competition
    llamadas: list = []

    async def y_la_rechazan(self, user_id, competition_id):
        leida = await original(self, user_id, competition_id)
        if leida is not None and str(user_id.value) == ana["user"]["id"] and not llamadas:
            llamadas.append(1)
            await _sql(
                "update enrollments set status = 'REJECTED' "
                "where competition_id = :c and user_id = :u",
                c=torneo["id"],
                u=ana["user"]["id"],
            )
        return leida

    set_auth_cookies(client, ana["cookies"])
    monkeypatch.setattr(
        SQLAlchemyEnrollmentRepository, "find_by_user_and_competition", y_la_rechazan
    )

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code in (200, 204), r.text
    assert (await _fila(ana["user"]["id"])).is_active is False
    estado = await _sql(
        "select status from enrollments where competition_id = :c and user_id = :u",
        c=torneo["id"],
        u=ana["user"]["id"],
    )
    assert estado.scalar() == "REJECTED"


async def test_borrar_con_una_solicitud_quita_el_aviso_de_que_pide_entrar(
    client: AsyncClient, buzon
):
    """
    Given: Ana pidió entrar por el enlace de Luis: Luis tiene «Ana pide entrar»
    When: Ana borra su cuenta (su solicitud se retira)
    Then: El aviso «pide entrar» de Luis se va: no hay nada que aprobar (la tarjeta no
          ofrece aprobar algo cancelado) y no cuenta
    """
    luis = await create_authenticated_user(
        client, "borra_aviso_luis@example.com", CLAVE, "Luis", "Org"
    )
    ana = await create_authenticated_user(
        client, "borra_aviso_ana@example.com", CLAVE, "Ana", "Pide"
    )
    await _solicitud_de(client, luis, ana)
    antes = await _sql(
        "select count(*) from activity_events where user_id = :u "
        "and type = 'INVITE_LINK_ENTRY_REQUESTED'",
        u=luis["user"]["id"],
    )
    assert antes.scalar() == 1
    set_auth_cookies(client, ana["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code in (200, 204), r.text
    despues = await _sql(
        "select count(*) from activity_events where user_id = :u "
        "and type = 'INVITE_LINK_ENTRY_REQUESTED'",
        u=luis["user"]["id"],
    )
    assert despues.scalar() == 0


async def test_el_repaso_de_apple_retenido_a_medias_no_deja_nada_retirado(
    client: AsyncClient, buzon, monkeypatch
):
    """
    Given: Ana, solo de Apple y con su borrado pendiente, con solicitudes en dos torneos;
           una se aprueba justo después de leerla y antes de bloquear su fila
    When: El repaso de los borrados pendientes de Apple pasa por ella
    Then: Sigue pendiente (la retiene esa inscripción): la otra solicitud sigue pendiente,
          sin números encolados, y su marca de borrado pendiente se queda (se confirma)
    """
    import contextlib

    from main import app
    from src.config.configuracion_de_push import ConfiguracionDePush
    from src.config.dependencies import borrado_por_apple_en_sesiones_propias, get_db_session
    from src.config.settings import Settings
    from src.modules.competition.infrastructure.persistence.sqlalchemy.enrollment_repository import (
        SQLAlchemyEnrollmentRepository,
    )
    from src.modules.user.infrastructure.persistence.sqlalchemy.unit_of_work import (
        SQLAlchemyUnitOfWork,
    )
    from tests.integration.api.v1.test_huecos_reservados_endpoints import _con_token

    monkeypatch.setattr(Settings, "PUSH", ConfiguracionDePush(apns=True))
    luis = await create_authenticated_user(
        client, "apple_medias_luis@example.com", CLAVE, "Luis", "Org"
    )
    eva = await create_authenticated_user(
        client, "apple_medias_eva@example.com", CLAVE, "Eva", "Org"
    )
    ana = await create_authenticated_user(
        client, "apple_medias_ana@example.com", CLAVE, "Ana", "Apple"
    )
    for organiza in (luis, eva):
        await _con_token(client, organiza)
    torneos = [(await _solicitud_de(client, o, ana))[0] for o in (luis, eva)]
    await _sql(
        "update users set password = null, apple_deletion_requested_at = now() where id = :u",
        u=ana["user"]["id"],
    )
    await _sql("delete from push_outbox")
    original = SQLAlchemyEnrollmentRepository.find_by_user_and_competition
    aprobada: list = []

    async def y_aprueban_la_primera(self, user_id, competition_id):
        leida = await original(self, user_id, competition_id)
        if leida is not None and str(user_id.value) == ana["user"]["id"] and not aprobada:
            aprobada.append(str(competition_id.value))
            await _sql(
                "update enrollments set status = 'APPROVED' "
                "where competition_id = :c and user_id = :u",
                c=str(competition_id.value),
                u=ana["user"]["id"],
            )
        return leida

    monkeypatch.setattr(
        SQLAlchemyEnrollmentRepository, "find_by_user_and_competition", y_aprueban_la_primera
    )

    @contextlib.asynccontextmanager
    async def _sesion():
        async with contextlib.aclosing(app.dependency_overrides[get_db_session]()) as sesiones:
            async for sesion in sesiones:
                yield sesion
                return

    async with _sesion() as sesion, _sesion() as actividad, _sesion() as revocaciones:
        borrado = borrado_por_apple_en_sesiones_propias(sesion, actividad, revocaciones)
        repaso = await borrado.borra_las_pendientes(SQLAlchemyUnitOfWork(sesion))

    assert repaso.borradas == 0
    assert (await _fila(ana["user"]["id"])).is_active is True
    marca = await _sql(
        "select apple_deletion_requested_at is not null from users where id = :u",
        u=ana["user"]["id"],
    )
    assert marca.scalar() is True
    la_otra = next(t["id"] for t in torneos if t["id"] not in aprobada)
    estado = await _sql(
        "select status from enrollments where competition_id = :c and user_id = :u",
        c=la_otra,
        u=ana["user"]["id"],
    )
    assert estado.scalar() == "REQUESTED"
    numeros = await _sql("select count(*) from push_outbox where kind = 'BADGE'")
    assert numeros.scalar() == 0
