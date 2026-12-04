"""
Las preferencias de la cuenta contra Postgres (ADR-064).

    #   caso                                                    | resultado
    ----|-----------------------------------------------------|--------------------------------
    R1  registro con `language: en`                             | 201; guardado, y current-user
                                                                |   lo da (zona null)
    R2  registro con un idioma raro                             | 201, sin idioma
    P1  PATCH con idioma y zona                                 | 200 con los dos; guardados
    P2  PATCH solo la zona                                      | el idioma sigue
    P3  PATCH {} / idioma «fr» / zona que no existe / > 64      | 422 sin repetir lo recibido;
                                                                |   nada cambia
    P4  PATCH con un campo de más / sin JSON                    | 422; el nombre del campo de
                                                                |   más tampoco sale
    P6  idioma como en el alta («ES», «es-ES», «en_GB»)         | 200 con «es» / «en»
    P7  idioma válido con una zona que no existe                | 200: el idioma se guarda, la
                                                                |   zona se ignora (sin eco)
    P5  sin sesión                                              | 401
    D1  borrar la propia cuenta                                 | las dos columnas, a NULL
"""

import pytest
from httpx import AsyncClient

from tests.conftest import create_authenticated_user, set_auth_cookies, sql_en_la_bd_de_test

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

RUTA = "/api/v1/users/me/preferences"
YO = "/api/v1/auth/current-user"
CLAVE = "V@l1dP@ss123!"


async def _fila(email: str) -> tuple:
    resultado = await sql_en_la_bd_de_test(
        "select language, time_zone from users where email = :e", e=email
    )
    return tuple(resultado.one())


async def _registra(client: AsyncClient, email: str, **extra):
    return await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": CLAVE,
            "first_name": "Ana",
            "last_name": "Golf",
            "accept_terms": True,
            **extra,
        },
    )


async def _con_sesion(client: AsyncClient, email: str) -> dict:
    datos = await create_authenticated_user(client, email, CLAVE, "Ana", "Golf")
    set_auth_cookies(client, datos["cookies"])
    return datos


async def test_register_with_language_stores_it_and_current_user_returns_it(
    client: AsyncClient,
):
    """
    R1. Given: Un registro con la web en inglés
    When: Se da de alta y entra
    Then: 201; la columna dice «en», y current-user da `language: en` y `time_zone: null`
    """
    alta = await _registra(client, "pref_r1@example.com", language="en")
    assert alta.status_code == 201, alta.text
    assert await _fila("pref_r1@example.com") == ("en", None)

    login = await client.post(
        "/api/v1/auth/login", json={"email": "pref_r1@example.com", "password": CLAVE}
    )
    assert login.status_code == 200, login.text
    assert (login.json()["user"]["language"], login.json()["user"]["time_zone"]) == ("en", None)
    yo = await client.get(YO)
    assert (yo.json()["language"], yo.json()["time_zone"]) == ("en", None)


async def test_register_with_unknown_language_signs_up_without_it(client: AsyncClient):
    """R2. Given un registro con `language: klingon` / Then 201 y sin idioma."""
    alta = await _registra(client, "pref_r2@example.com", language="klingon")

    assert alta.status_code == 201, alta.text
    assert await _fila("pref_r2@example.com") == (None, None)


async def test_patch_both_preferences_returns_and_stores_them(client: AsyncClient):
    """
    P1. Given: Una cuenta sin preferencias
    When: PATCH con inglés y la zona de México
    Then: 200 con las dos; guardadas, y current-user las da
    """
    await _con_sesion(client, "pref_p1@example.com")

    r = await client.patch(RUTA, json={"language": "en", "time_zone": "America/Mexico_City"})

    assert r.status_code == 200, r.text
    assert r.json() == {"language": "en", "time_zone": "America/Mexico_City"}
    assert await _fila("pref_p1@example.com") == ("en", "America/Mexico_City")
    yo = (await client.get(YO)).json()
    assert (yo["language"], yo["time_zone"]) == ("en", "America/Mexico_City")


async def test_patch_only_time_zone_keeps_the_language(client: AsyncClient):
    """P2. Given una cuenta en inglés / When PATCH solo la zona / Then el idioma sigue."""
    await _con_sesion(client, "pref_p2@example.com")
    await client.patch(RUTA, json={"language": "en"})

    r = await client.patch(RUTA, json={"time_zone": "Asia/Tokyo"})

    assert r.status_code == 200, r.text
    assert r.json() == {"language": "en", "time_zone": "Asia/Tokyo"}


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"language": None, "time_zone": None},
        {"language": "fr"},
        {"time_zone": "Calle/Mayor_12"},
        {"time_zone": "europe/madrid"},
        {"language": "klingon-KL"},
        {"time_zone": "Europe/" + "Z" * 60},
    ],
)
async def test_patch_invalid_body_is_422_without_echo_and_changes_nothing(
    client: AsyncClient, cuerpo
):
    """
    P3. Given: Una cuenta en español
    When: PATCH sin preferencias, con un idioma que no es es/en o una zona que no existe
    Then: 422, el error no repite lo recibido, y nada cambia
    """
    await _con_sesion(client, "pref_p3@example.com")
    await client.patch(RUTA, json={"language": "es"})

    r = await client.patch(RUTA, json=cuerpo)

    assert r.status_code == 422, r.text
    for valor in cuerpo.values():
        if valor:
            assert valor not in r.text
    assert await _fila("pref_p3@example.com") == ("es", None)


@pytest.mark.parametrize(
    "contenido",
    [b'{"language": "en", "campo_secreto_de_mas": "x"}', b"no es json", b"[1, 2]"],
)
async def test_patch_extra_field_or_not_json_is_422(client: AsyncClient, contenido):
    """P4. Given un campo de más, algo que no es JSON o una lista / Then 422."""
    await _con_sesion(client, "pref_p4@example.com")

    r = await client.patch(RUTA, content=contenido, headers={"Content-Type": "application/json"})

    assert r.status_code == 422, r.text
    assert "campo_secreto_de_mas" not in r.text


@pytest.mark.parametrize(("enviado", "guardado"), [("ES", "es"), ("es-ES", "es"), ("en_GB", "en")])
async def test_patch_language_accepts_the_sign_up_forms(client: AsyncClient, enviado, guardado):
    """P6. Given las formas de idioma del alta / When PATCH / Then 200 con su idioma."""
    await _con_sesion(client, "pref_p6@example.com")

    r = await client.patch(RUTA, json={"language": enviado})

    assert r.status_code == 200, r.text
    assert r.json()["language"] == guardado
    assert await _fila("pref_p6@example.com") == (guardado, None)


@pytest.mark.parametrize("zona", ["europe/madrid", "Calle/Mayor_12"])
async def test_patch_language_with_unknown_zone_keeps_the_language(client: AsyncClient, zona):
    """
    P7. Given: Una cuenta en español con la zona de Tokio
    When: PATCH con inglés y una zona que el servidor no conoce
    Then: 200: el inglés se guarda y la zona se ignora (sigue la de Tokio), sin repetirla
    """
    await _con_sesion(client, "pref_p7@example.com")
    await client.patch(RUTA, json={"language": "es", "time_zone": "Asia/Tokyo"})

    r = await client.patch(RUTA, json={"language": "en", "time_zone": zona})

    assert r.status_code == 200, r.text
    assert r.json() == {"language": "en", "time_zone": "Asia/Tokyo"}
    assert zona not in r.text
    assert await _fila("pref_p7@example.com") == ("en", "Asia/Tokyo")


async def test_patch_without_session_is_401(client: AsyncClient):
    """P5. Given ninguna sesión / When PATCH / Then 401."""
    client.cookies.clear()

    r = await client.patch(RUTA, json={"language": "en"})

    assert r.status_code == 401


async def test_deleting_own_account_clears_both_preferences(client: AsyncClient):
    """
    D1. Given: Una cuenta con idioma y zona
    When: La borra su dueño (se anonimiza)
    Then: Las dos columnas, a NULL
    """
    datos = await _con_sesion(client, "pref_d1@example.com")
    await client.patch(RUTA, json={"language": "en", "time_zone": "Asia/Tokyo"})

    r = await client.post(
        "/api/v1/users/me/delete",
        json={"password": CLAVE},
        headers={"X-CSRF-Token": client.cookies.get("csrf_token", "")},
    )

    assert r.status_code == 200, r.text
    resultado = await sql_en_la_bd_de_test(
        "select language, time_zone, anonymized_at is not null from users where id = :id",
        id=datos["user"]["id"],
    )
    assert tuple(resultado.one()) == (None, None, True)
