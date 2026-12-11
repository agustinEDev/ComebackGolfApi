"""
Borrar la propia cuenta, por la API (1 dic 2026; anonimizada desde el 2 dic, ADR-059).

  A1 con contraseña y sin nada: 200 deleted, anonimizada («Jugador eliminado»), sin cookies,
     sin sesiones, avisos; sus amistades, denuncias y fotos fuera; los Términos, fechados
  A2 con un torneo suyo ya terminado: 200 deleted, y el torneo sigue a su nombre
  B1 inscrito en un torneo vivo ajeno: 409 ACCOUNT_IN_ACTIVE_COMPETITION, role enrolled
  B1 inscrito en uno terminado: 200 deleted; la inscripción se queda, la invitación no
  B2 organizador de un torneo vivo: 409 con el torneo (id, nombre, organizer), sin correos
  C1 contraseña equivocada: 401 CURRENT_PASSWORD_INCORRECT, nada cambia
  D4 sin contraseña: pide el código (202) y con él se borra (y se gasta)
  D5 código equivocado: 400 INVALID_DELETION_CODE y un fallo apuntado
  D6 administrador: 403 ADMIN_CANNOT_DELETE_OWN_ACCOUNT en las dos rutas, nada cambia
  D7 la confirmación que no toca: 400 CONFIRMATION_METHOD_MISMATCH; las dos o ninguna: 422
  C2 pedir el código con contraseña: 400 ACCOUNT_HAS_PASSWORD
"""

from uuid import uuid4

import pytest
from httpx import AsyncClient

from main import app
from src.config.dependencies import get_buzon_de_la_app
from tests.conftest import (
    _CORREO_DEL_TEST,
    create_admin_user,
    create_authenticated_user,
    create_competition,
    inscrito_por_invitacion,
    set_auth_cookies,
    sql_en_la_bd_de_test as _sql,
)

pytestmark = pytest.mark.asyncio

CLAVE = "V@l1dP@ss123!"
BORRAR = "/api/v1/users/me/delete"
CODIGO = "/api/v1/users/me/deletion-code"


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


async def _con_sesion(client: AsyncClient, email: str) -> dict:
    datos = await create_authenticated_user(client, email, CLAVE, "Ana", "Lopez")
    set_auth_cookies(client, datos["cookies"])
    return datos


async def _solo_google(client: AsyncClient, email: str) -> dict:
    datos = await _con_sesion(client, email)
    await _sql("update users set password = null where email = :e", e=email)
    return datos


async def _fila(user_id: str):
    resultado = await _sql(
        "select is_active, deletion_code_hash, deletion_code_attempts, anonymized_at, "
        "first_name, last_name, alias, email, password, email_verified, handicap, "
        "country_code, gender, share_activity "
        "from users where id = :id",
        id=user_id,
    )
    return resultado.first()


async def _cuantas(tabla: str, columna: str, user_id: str) -> int:
    resultado = await _sql(f"select count(*) from {tabla} where {columna} = :id", id=user_id)
    return resultado.scalar_one()


def _cookies_borradas(respuesta) -> set[str]:
    """Las cookies que la respuesta manda borrar (Max-Age=0)."""
    return {
        cabecera.split("=", 1)[0]
        for cabecera in respuesta.headers.get_list("set-cookie")
        if "max-age=0" in cabecera.lower()
    }


async def test_borrar_sin_nada_en_juego_la_anonimiza_y_quita_las_cookies(
    client: AsyncClient, buzon
):
    """
    Given: Una cuenta con contraseña, amistades, una denuncia hecha y otra recibida, una
           foto de perfil y los Términos aceptados, en nada que siga en juego
    When: POST /users/me/delete con su contraseña
    Then: 200 deleted; la fila sigue, como «Jugador eliminado», sin correo, contraseña ni
          datos, inactiva y con anonymized_at; sin sesiones ni dispositivos ni historial
          de contraseñas; sus amistades, denuncias y fotos fuera; los Términos se quedan,
          fechados; el correo va a su dirección de antes y el buzón recibe su id
    """
    datos = await _con_sesion(client, "borra_a1@example.com")
    user_id = datos["user"]["id"]
    otro = await create_authenticated_user(
        client, "borra_a1_otro@example.com", CLAVE, "Luis", "Otro"
    )
    set_auth_cookies(client, datos["cookies"])
    await _sql(
        "insert into friendships (id, requester_id, addressee_id, status, created_at, updated_at)"
        " values (:f, :a, :b, 'ACCEPTED', now(), now())",
        f=str(uuid4()),
        a=otro["user"]["id"],
        b=user_id,
    )
    for quien, a_quien in ((user_id, otro["user"]["id"]), (otro["user"]["id"], user_id)):
        await _sql(
            "insert into player_reports (id, reporter_id, reported_id, reason, created_at)"
            " values (:r, :a, :b, 'OTHER', now())",
            r=str(uuid4()),
            a=quien,
            b=a_quien,
        )
    await _sql(
        "insert into profile_photos (id, user_id, image_data, content_type, created_at)"
        " values (:p, :u, :img, 'image/webp', now())",
        p=str(uuid4()),
        u=user_id,
        img=b"x",
    )

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 200, r.text
    assert r.json() == {"result": "deleted"}
    fila = await _fila(user_id)
    assert (fila.first_name, fila.last_name, fila.alias) == ("Jugador", "eliminado", None)
    assert fila.email == f"deleted-{user_id}@deleted.example"
    assert fila.password is None and fila.handicap is None
    assert fila.country_code is None and fila.gender is None
    assert fila.is_active is False and fila.email_verified is False
    assert fila.share_activity is False and fila.anonymized_at is not None
    assert {"access_token", "refresh_token", "csrf_token"} <= _cookies_borradas(r)
    for tabla in ("refresh_tokens", "user_devices", "password_history", "profile_photos"):
        assert await _cuantas(tabla, "user_id", user_id) == 0, tabla
    assert await _cuantas("friendships", "addressee_id", user_id) == 0
    assert await _cuantas("player_reports", "reporter_id", user_id) == 0
    assert await _cuantas("player_reports", "reported_id", user_id) == 0
    terminos = await _sql(
        "select count(*), count(user_deleted_at) from terms_acceptances where user_id = :id",
        id=user_id,
    )
    total, fechadas = terminos.one()
    assert total == fechadas
    _CORREO_DEL_TEST["mock"].send_account_deleted_notice.assert_awaited_once_with(
        "borra_a1@example.com", "Ana"
    )
    [aviso] = buzon.enviados
    assert user_id in aviso["text"] and "anonimizada" in aviso["text"]
    assert aviso["reply_to"] is None and "borra_a1@example.com" not in aviso["text"]


async def test_borrar_con_un_torneo_suyo_terminado_lo_deja_a_su_nombre(client: AsyncClient, buzon):
    """
    Given: Una cuenta que creó un torneo ya COMPLETED
    When: POST /users/me/delete con su contraseña
    Then: 200 deleted, y el torneo sigue, con ella de creadora (anonimizada)
    """
    datos = await _con_sesion(client, "borra_a2@example.com")
    competicion = await create_competition(client, datos["cookies"])
    await _sql("update competitions set status = 'COMPLETED' where id = :id", id=competicion["id"])
    set_auth_cookies(client, datos["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 200, r.text
    creador = await _sql("select creator_id from competitions where id = :id", id=competicion["id"])
    assert str(creador.scalar_one()) == datos["user"]["id"]


async def test_borrar_organizando_un_torneo_vivo_da_409_con_el_torneo(client: AsyncClient, buzon):
    """
    Given: Una cuenta que ha creado un torneo que no ha terminado
    When: POST /users/me/delete con su contraseña
    Then: 409 ACCOUNT_IN_ACTIVE_COMPETITION con `blocking` (id, nombre y organizer); la
          cuenta sigue igual y activa, con sus sesiones; no sale ningún correo ni aviso
    """
    datos = await _con_sesion(client, "borra_b2@example.com")
    competicion = await create_competition(client, datos["cookies"])
    set_auth_cookies(client, datos["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 409, r.text
    cuerpo = r.json()
    assert cuerpo["error_code"] == "ACCOUNT_IN_ACTIVE_COMPETITION"
    assert cuerpo["blocking"] == [
        {
            "type": "competition",
            "id": competicion["id"],
            "name": competicion["name"],
            "role": "organizer",
        }
    ]
    fila = await _fila(datos["user"]["id"])
    assert fila.is_active is True and fila.anonymized_at is None and fila.first_name == "Ana"
    assert await _cuantas("refresh_tokens", "user_id", datos["user"]["id"]) > 0
    _CORREO_DEL_TEST["mock"].send_account_deleted_notice.assert_not_awaited()
    assert buzon.enviados == []


async def test_borrar_con_la_contrasena_equivocada_da_401_y_no_cambia_nada(
    client: AsyncClient, buzon
):
    """
    Given: Una cuenta con contraseña
    When: POST /users/me/delete con otra
    Then: 401 CURRENT_PASSWORD_INCORRECT; la cuenta sigue activa y nadie recibe nada
    """
    datos = await _con_sesion(client, "borra_d3@example.com")

    r = await client.post(BORRAR, json={"password": "Otra!Clave-Mala9"}, headers=_csrf(client))

    assert r.status_code == 401, r.text
    assert r.json()["error_code"] == "CURRENT_PASSWORD_INCORRECT"
    fila = await _fila(datos["user"]["id"])
    assert fila is not None and fila.is_active is True and fila.anonymized_at is None
    assert buzon.enviados == []


async def test_borrar_sin_contrasena_con_el_codigo_del_correo_la_borra(client: AsyncClient, buzon):
    """
    Given: Una cuenta solo de Google
    When: Pide el código (202) y lo manda a POST /users/me/delete
    Then: 200 deleted; en la BD solo estuvo el hash, nunca el código, y se gastó
    """
    datos = await _solo_google(client, "borra_d4@example.com")

    pedido = await client.post(CODIGO, headers=_csrf(client))
    assert pedido.status_code == 202, pedido.text
    codigo = _CORREO_DEL_TEST["mock"].send_account_deletion_code.call_args.args[2]
    fila = await _fila(datos["user"]["id"])
    assert fila.deletion_code_hash and fila.deletion_code_hash != codigo

    r = await client.post(BORRAR, json={"code": codigo}, headers=_csrf(client))

    assert r.status_code == 200, r.text
    assert r.json() == {"result": "deleted"}
    fila = await _fila(datos["user"]["id"])
    assert fila.anonymized_at is not None and fila.deletion_code_hash is None


async def test_borrar_con_un_codigo_equivocado_da_400_y_cuenta_un_fallo(client: AsyncClient, buzon):
    """
    Given: Una cuenta solo de Google con un código pedido
    When: Manda otro código
    Then: 400 INVALID_DELETION_CODE, un fallo apuntado y la cuenta sigue
    """
    datos = await _solo_google(client, "borra_d5@example.com")
    await client.post(CODIGO, headers=_csrf(client))
    codigo = _CORREO_DEL_TEST["mock"].send_account_deletion_code.call_args.args[2]
    otro = f"{(int(codigo) + 1) % 1_000_000:06d}"

    r = await client.post(BORRAR, json={"code": otro}, headers=_csrf(client))

    assert r.status_code == 400, r.text
    assert r.json()["error_code"] == "INVALID_DELETION_CODE"
    fila = await _fila(datos["user"]["id"])
    assert fila.is_active is True and fila.deletion_code_attempts == 1


@pytest.mark.parametrize("ruta", [BORRAR, CODIGO])
async def test_borrar_siendo_administrador_da_403_y_no_cambia_nada(
    client: AsyncClient, buzon, ruta
):
    """
    Given: Un administrador
    When: Pide el código o borra su cuenta con su contraseña
    Then: 403 ADMIN_CANNOT_DELETE_OWN_ACCOUNT; la cuenta sigue activa
    """
    datos = await create_admin_user(client, "borra_d6@example.com", CLAVE, "Admin", "Uno")
    set_auth_cookies(client, datos["cookies"])

    cuerpo = {"password": CLAVE} if ruta == BORRAR else None
    r = await client.post(ruta, json=cuerpo, headers=_csrf(client))

    assert r.status_code == 403, r.text
    assert r.json()["error_code"] == "ADMIN_CANNOT_DELETE_OWN_ACCOUNT"
    fila = await _fila(datos["user"]["id"])
    assert fila is not None and fila.is_active is True
    assert buzon.enviados == []


async def test_borrar_con_codigo_teniendo_contrasena_da_400(client: AsyncClient, buzon):
    """
    Given: Una cuenta con contraseña
    When: Manda un código
    Then: 400 CONFIRMATION_METHOD_MISMATCH
    """
    await _con_sesion(client, "borra_d7a@example.com")

    r = await client.post(BORRAR, json={"code": "123456"}, headers=_csrf(client))

    assert r.status_code == 400, r.text
    assert r.json()["error_code"] == "CONFIRMATION_METHOD_MISMATCH"


async def test_borrar_con_contrasena_sin_tenerla_da_400(client: AsyncClient, buzon):
    """
    Given: Una cuenta solo de Google
    When: Manda una contraseña
    Then: 400 CONFIRMATION_METHOD_MISMATCH
    """
    await _solo_google(client, "borra_d7b@example.com")

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 400, r.text
    assert r.json()["error_code"] == "CONFIRMATION_METHOD_MISMATCH"


@pytest.mark.parametrize(
    "cuerpo",
    [{}, {"password": CLAVE, "code": "123456"}, {"code": "12a456"}, {"code": "1234567"}],
)
async def test_borrar_con_las_dos_o_ninguna_o_un_codigo_mal_formado_da_422(
    client: AsyncClient, buzon, cuerpo
):
    """
    Given: Una cuenta
    When: Manda las dos confirmaciones, ninguna o un código que no son 6 cifras
    Then: 422, y la cuenta sigue
    """
    datos = await _con_sesion(client, "borra_d7c@example.com")

    r = await client.post(BORRAR, json=cuerpo, headers=_csrf(client))

    assert r.status_code == 422, r.text
    assert (await _fila(datos["user"]["id"])).anonymized_at is None


async def test_pedir_el_codigo_con_contrasena_da_400(client: AsyncClient, buzon):
    """
    Given: Una cuenta con contraseña
    When: Pide el código de borrado
    Then: 400 ACCOUNT_HAS_PASSWORD y no sale ningún correo
    """
    await _con_sesion(client, "borra_c2@example.com")

    r = await client.post(CODIGO, headers=_csrf(client))

    assert r.status_code == 400, r.text
    assert r.json()["error_code"] == "ACCOUNT_HAS_PASSWORD"
    _CORREO_DEL_TEST["mock"].send_account_deletion_code.assert_not_awaited()


async def test_borrar_inscrito_en_un_torneo_vivo_ajeno_da_409_enrolled(client: AsyncClient, buzon):
    """
    Given: Ana, inscrita (aceptó la invitación) en un torneo de Luis que no ha terminado,
           sin golpes ni partidos
    When: Ana borra su cuenta con su contraseña
    Then: 409 con el torneo y el papel «enrolled»; Ana sigue igual
    """
    luis = await create_authenticated_user(
        client, "borra_ins_luis@example.com", CLAVE, "Luis", "Org"
    )
    competicion = await create_competition(client, luis["cookies"])
    ana = await create_authenticated_user(
        client, "borra_ins_ana@example.com", CLAVE, "Ana", "Jugadora"
    )
    await inscrito_por_invitacion(client, luis["cookies"], competicion["id"], ana)
    set_auth_cookies(client, ana["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 409, r.text
    [bloqueo] = r.json()["blocking"]
    assert (bloqueo["type"], bloqueo["id"], bloqueo["role"]) == (
        "competition",
        competicion["id"],
        "enrolled",
    )
    assert (await _fila(ana["user"]["id"])).is_active is True
    assert buzon.enviados == []


async def test_borrar_inscrito_en_un_torneo_terminado_la_anonimiza_y_guarda_la_inscripcion(
    client: AsyncClient, buzon
):
    """
    Given: Ana, inscrita por invitación en un torneo de Luis que ya está COMPLETED
    When: Ana borra su cuenta
    Then: 200 deleted; su inscripción se queda (a nombre de la cuenta anonimizada) y la
          invitación que recibió, que llevaba su correo, no
    """
    luis = await create_authenticated_user(
        client, "borra_fin_luis@example.com", CLAVE, "Luis", "Org"
    )
    competicion = await create_competition(client, luis["cookies"])
    ana = await create_authenticated_user(
        client, "borra_fin_ana@example.com", CLAVE, "Ana", "Jugadora"
    )
    await inscrito_por_invitacion(client, luis["cookies"], competicion["id"], ana)
    await _sql("update competitions set status = 'COMPLETED' where id = :id", id=competicion["id"])
    assert await _cuantas("invitations", "invitee_user_id", ana["user"]["id"]) == 1
    set_auth_cookies(client, ana["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 200, r.text
    assert r.json() == {"result": "deleted"}
    assert await _cuantas("enrollments", "user_id", ana["user"]["id"]) == 1
    assert await _cuantas("invitations", "invitee_user_id", ana["user"]["id"]) == 0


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
