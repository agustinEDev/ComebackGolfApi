"""
Borrar la propia cuenta, por la API (1 dic 2026, ADR-059).

  D1 con contraseña y sin actividad: 200 deleted, ya no existe, sin cookies, avisos
  D2 con actividad (ha creado un torneo): 200 deactivated, inactiva, sesiones revocadas
  D3 contraseña equivocada: 401 CURRENT_PASSWORD_INCORRECT, nada cambia
  D4 sin contraseña: pide el código (202) y con él se borra
  D5 código equivocado: 400 INVALID_DELETION_CODE y un fallo apuntado; usado, no vale otra vez
  D6 administrador: 403 ADMIN_CANNOT_DELETE_OWN_ACCOUNT en las dos rutas, nada cambia
  D7 la confirmación que no toca: 400 CONFIRMATION_METHOD_MISMATCH; las dos o ninguna: 422
  C2 pedir el código con contraseña: 400 ACCOUNT_HAS_PASSWORD
"""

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


async def _fila(email: str):
    resultado = await _sql(
        "select is_active, deletion_code_hash, deletion_code_attempts, deletion_requested_at "
        "from users where email = :e",
        e=email,
    )
    return resultado.first()


def _cookies_borradas(respuesta) -> set[str]:
    """Las cookies que la respuesta manda borrar (Max-Age=0)."""
    return {
        cabecera.split("=", 1)[0]
        for cabecera in respuesta.headers.get_list("set-cookie")
        if "max-age=0" in cabecera.lower()
    }


async def test_borrar_sin_actividad_con_su_contrasena_la_borra_y_quita_las_cookies(
    client: AsyncClient, buzon
):
    """
    Given: Una cuenta con contraseña y sin actividad de otros
    When: POST /users/me/delete con su contraseña
    Then: 200 deleted; la cuenta ya no existe, la respuesta borra las cookies de sesión,
          le llega el correo y el buzón de la app recibe su id
    """
    datos = await _con_sesion(client, "borra_d1@example.com")

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 200, r.text
    assert r.json() == {"result": "deleted"}
    assert await _fila("borra_d1@example.com") is None
    assert {"access_token", "refresh_token", "csrf_token"} <= _cookies_borradas(r)
    _CORREO_DEL_TEST["mock"].send_account_deleted_notice.assert_awaited_once()
    [aviso] = buzon.enviados
    assert datos["user"]["id"] in aviso["text"]
    # Borrada del todo: no queda su correo en el buzón
    assert aviso["reply_to"] is None


async def test_borrar_con_actividad_la_desactiva_y_cierra_sus_sesiones(client: AsyncClient, buzon):
    """
    Given: Una cuenta que ha creado un torneo (otros dependen de él)
    When: POST /users/me/delete con su contraseña
    Then: 200 deactivated; la cuenta sigue, inactiva, sin sesiones vivas, y el buzón
          recibe su id y el motivo
    """
    datos = await _con_sesion(client, "borra_d2@example.com")
    await create_competition(client, datos["cookies"])
    set_auth_cookies(client, datos["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 200, r.text
    assert r.json() == {"result": "deactivated"}
    fila = await _fila("borra_d2@example.com")
    assert fila is not None and fila.is_active is False
    # La supresión pendiente, apuntada en la cuenta
    assert fila.deletion_requested_at is not None
    vivas = await _sql(
        "select count(*) from refresh_tokens where user_id = :id and revoked = false",
        id=datos["user"]["id"],
    )
    assert vivas.scalar_one() == 0
    [aviso] = buzon.enviados
    assert "competition" in aviso["text"]
    _CORREO_DEL_TEST["mock"].send_account_deactivated_notice.assert_awaited_once()


async def test_borrar_con_la_contrasena_equivocada_da_401_y_no_cambia_nada(
    client: AsyncClient, buzon
):
    """
    Given: Una cuenta con contraseña
    When: POST /users/me/delete con otra
    Then: 401 CURRENT_PASSWORD_INCORRECT; la cuenta sigue activa y nadie recibe nada
    """
    await _con_sesion(client, "borra_d3@example.com")

    r = await client.post(BORRAR, json={"password": "Otra!Clave-Mala9"}, headers=_csrf(client))

    assert r.status_code == 401, r.text
    assert r.json()["error_code"] == "CURRENT_PASSWORD_INCORRECT"
    fila = await _fila("borra_d3@example.com")
    assert fila is not None and fila.is_active is True
    assert buzon.enviados == []


async def test_borrar_sin_contrasena_con_el_codigo_del_correo_la_borra(client: AsyncClient, buzon):
    """
    Given: Una cuenta solo de Google
    When: Pide el código (202) y lo manda a POST /users/me/delete
    Then: 200 deleted; en la BD solo estuvo el hash, nunca el código
    """
    await _solo_google(client, "borra_d4@example.com")

    pedido = await client.post(CODIGO, headers=_csrf(client))
    assert pedido.status_code == 202, pedido.text
    codigo = _CORREO_DEL_TEST["mock"].send_account_deletion_code.call_args.args[2]
    fila = await _fila("borra_d4@example.com")
    assert fila.deletion_code_hash and fila.deletion_code_hash != codigo

    r = await client.post(BORRAR, json={"code": codigo}, headers=_csrf(client))

    assert r.status_code == 200, r.text
    assert r.json() == {"result": "deleted"}
    assert await _fila("borra_d4@example.com") is None


async def test_borrar_con_un_codigo_equivocado_da_400_y_cuenta_un_fallo(client: AsyncClient, buzon):
    """
    Given: Una cuenta solo de Google con un código pedido
    When: Manda otro código
    Then: 400 INVALID_DELETION_CODE, un fallo apuntado y la cuenta sigue
    """
    await _solo_google(client, "borra_d5@example.com")
    await client.post(CODIGO, headers=_csrf(client))
    codigo = _CORREO_DEL_TEST["mock"].send_account_deletion_code.call_args.args[2]
    otro = f"{(int(codigo) + 1) % 1_000_000:06d}"

    r = await client.post(BORRAR, json={"code": otro}, headers=_csrf(client))

    assert r.status_code == 400, r.text
    assert r.json()["error_code"] == "INVALID_DELETION_CODE"
    fila = await _fila("borra_d5@example.com")
    assert fila.is_active is True and fila.deletion_code_attempts == 1


async def test_borrar_con_el_codigo_lo_gasta(client: AsyncClient, buzon):
    """
    Given: Una cuenta solo de Google con actividad, desactivada ya con su código
    When: Se mira el código guardado
    Then: Ya no hay ninguno: se gastó al usarlo (el caso de uso lo prueba reenviándolo;
          aquí la sesión ya no existe)
    """
    datos = await _solo_google(client, "borra_d5b@example.com")
    await create_competition(client, datos["cookies"])
    set_auth_cookies(client, datos["cookies"])
    await client.post(CODIGO, headers=_csrf(client))
    codigo = _CORREO_DEL_TEST["mock"].send_account_deletion_code.call_args.args[2]
    primera = await client.post(BORRAR, json={"code": codigo}, headers=_csrf(client))
    assert primera.json() == {"result": "deactivated"}

    fila = await _fila("borra_d5b@example.com")
    assert fila.deletion_code_hash is None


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
    fila = await _fila("borra_d6@example.com")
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
    await _con_sesion(client, "borra_d7c@example.com")

    r = await client.post(BORRAR, json=cuerpo, headers=_csrf(client))

    assert r.status_code == 422, r.text
    assert await _fila("borra_d7c@example.com") is not None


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


async def test_borrar_inscrito_en_un_torneo_vivo_ajeno_la_desactiva(client: AsyncClient, buzon):
    """
    Given: Ana, inscrita (aceptó la invitación) en un torneo de Luis que no ha terminado,
           sin golpes ni partidos
    When: Ana borra su cuenta con su contraseña
    Then: 200 deactivated, no deleted: borrarla dejaría un hueco en los equipos; y si el
          torneo ya terminó, sí se borra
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

    assert r.status_code == 200, r.text
    assert r.json() == {"result": "deactivated"}
    [aviso] = buzon.enviados
    assert "enrolled" in aviso["text"]


async def test_borrar_inscrito_en_un_torneo_terminado_la_borra(client: AsyncClient, buzon):
    """
    Given: Ana, inscrita en un torneo de Luis que ya está COMPLETED, sin golpes ni partidos
    When: Ana borra su cuenta
    Then: 200 deleted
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
    set_auth_cookies(client, ana["cookies"])

    r = await client.post(BORRAR, json={"password": CLAVE}, headers=_csrf(client))

    assert r.status_code == 200, r.text
    assert r.json() == {"result": "deleted"}
