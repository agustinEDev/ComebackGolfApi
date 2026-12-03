"""
«Iniciar sesión con Apple» de punta a punta (ADR-060), con un Apple falso (nada sale a la
red) y la sesión como la de producción:

  vuelta (form_post, sin CSRF) → 303 al front con ticket y state → POST /auth/apple con el
  ticket y el nonce (sin CSRF) → cookies de sesión, cuenta y vínculo con el token cifrado

y vincular (con CSRF y la marca), desvincular (revoca y saca de la cola), y Apple apagado
(404 en todas sus rutas).
"""

from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import AsyncClient

from main import app
from src.config.dependencies import (
    get_apple_sign_in_service,
    get_cifrado_de_secretos,
    get_google_oauth_service,
)
from src.config.rate_limit import limiter
from src.config.settings import settings
from src.modules.user.application.ports.google_oauth_service_interface import GoogleUserInfo
from tests.conftest import create_authenticated_user, set_auth_cookies, sql_en_la_bd_de_test
from tests.unit.modules.user.apple_de_prueba import NONCE, SERVICES_ID, AppleFalso, cifrado

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("sesion_como_en_produccion")]

CLAVE = "V@l1dP@ss123!"
STATE = "login:" + "b" * 32


@pytest.fixture
def apple(monkeypatch):
    """Apple encendido con un servicio falso y el cifrado de prueba."""
    falso = AppleFalso()
    monkeypatch.setattr(type(settings), "apple_habilitado", property(lambda s: True))
    app.dependency_overrides[get_apple_sign_in_service] = lambda: falso
    app.dependency_overrides[get_cifrado_de_secretos] = cifrado
    limiter.reset()
    yield falso
    app.dependency_overrides.pop(get_apple_sign_in_service, None)
    app.dependency_overrides.pop(get_cifrado_de_secretos, None)
    limiter.reset()


async def _vuelta(client: AsyncClient, *, state: str = STATE, **campos) -> dict[str, list[str]]:
    """La vuelta de Apple: 303 sin caché ni Referer, y lo que lleva la dirección."""
    r = await client.post(
        "/api/v1/auth/apple/callback", data={"code": "code-1", "state": state, **campos}
    )
    assert r.status_code == 303, r.text
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    destino = urlsplit(r.headers["location"])
    assert destino.path == "/auth/apple/callback"
    return parse_qs(destino.query)


async def _vinculos(email: str) -> list[tuple]:
    resultado = await sql_en_la_bd_de_test(
        "select o.provider, o.provider_user_id, o.client_id, o.refresh_token_cifrado "
        "from user_oauth_accounts o join users u on u.id = o.user_id where u.email = :e",
        e=email,
    )
    return resultado.fetchall()


async def _cola() -> int:
    resultado = await sql_en_la_bd_de_test("select count(*) from apple_revocations_pending")
    return resultado.scalar_one()


async def test_callback_then_login_creates_account_with_session_cookies(
    client: AsyncClient, apple: AppleFalso
):
    """
    Given: Nadie con el correo que da Apple
    When: Apple vuelve (sin CSRF) y el front manda el ticket con su nonce (sin CSRF)
    Then: 303 con ticket y el mismo state; 200 con las cookies de sesión, cuenta nueva con
          el nombre de la vuelta, sin name_missing; vínculo con el token cifrado y su
          client id; el canje, como WEB y con ese nonce
    """
    consulta = await _vuelta(
        client, user='{"name":{"firstName":"Ana","lastName":"Lopez"},"email":"x@y.z"}'
    )
    assert consulta["state"] == [STATE]

    r = await client.post(
        "/api/v1/auth/apple", json={"ticket": consulta["ticket"][0], "nonce": NONCE}
    )

    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert cuerpo["is_new_user"] is True and cuerpo["name_missing"] is False
    assert (cuerpo["user"]["first_name"], cuerpo["user"]["last_name"]) == ("Ana", "Lopez")
    for nombre in ("access_token", "refresh_token", "csrf_token"):
        assert client.cookies.get(nombre), nombre
    ((proveedor, sub, client_id, token),) = await _vinculos("ana@example.com")
    assert (proveedor, sub, client_id) == ("apple", "apple-sub-1", SERVICES_ID)
    assert token and "apple-refresh-1" not in token
    assert [(c.raw_nonce, c.from_app) for c in apple.canjes] == [(NONCE, False)]


async def test_login_without_name_flags_name_missing(client: AsyncClient, apple: AppleFalso):
    """
    Given: Una vuelta sin `user` (Apple no dio el nombre)
    When: Se entra
    Then: Cuenta nueva sin nombre y name_missing (el front lleva a completar el perfil)
    """
    consulta = await _vuelta(client)

    r = await client.post(
        "/api/v1/auth/apple", json={"ticket": consulta["ticket"][0], "nonce": NONCE}
    )

    assert r.status_code == 200, r.text
    assert r.json()["name_missing"] is True


async def test_login_with_a_reused_or_forged_ticket_answers_apple_auth_failed(
    client: AsyncClient, apple: AppleFalso
):
    """
    Given: Un ticket manipulado
    When: Se entra con él
    Then: 400 APPLE_AUTH_FAILED, sin cookies de sesión ni canje
    """
    consulta = await _vuelta(client)

    r = await client.post(
        "/api/v1/auth/apple", json={"ticket": consulta["ticket"][0][:-3] + "AAA", "nonce": NONCE}
    )

    assert (r.status_code, r.json()["error_code"]) == (400, "APPLE_AUTH_FAILED")
    assert client.cookies.get("access_token") is None
    assert apple.canjes == []


async def test_native_login_needs_no_csrf_and_uses_the_body_name(
    client: AsyncClient, apple: AppleFalso
):
    """
    Given: La hoja nativa de iOS, sin sesión ni CSRF
    When: POST /auth/apple/native con el código, el nonce y el nombre
    Then: 200 con la cuenta nueva y ese nombre
    """
    r = await client.post(
        "/api/v1/auth/apple/native",
        json={
            "authorization_code": "n-1",
            "nonce": NONCE,
            "given_name": "Ana",
            "family_name": "Lopez",
        },
    )

    assert r.status_code == 200, r.text
    assert r.json()["user"]["first_name"] == "Ana"


async def test_link_without_csrf_is_refused(client: AsyncClient, apple: AppleFalso, monkeypatch):
    """
    Given: Un usuario con sesión y el CSRF de verdad (TEST_CSRF)
    When: Apple vuelve sin CSRF (exenta) y luego POST /auth/apple/link sin la cabecera
    Then: La vuelta, 303; el vínculo, 403 del CSRF: vincular no está exento
    """
    datos = await create_authenticated_user(client, "link@example.com", CLAVE, "Ana", "Lopez")
    set_auth_cookies(client, datos["cookies"])
    monkeypatch.setenv("TEST_CSRF", "true")
    consulta = await _vuelta(client, state="link:" + "c" * 32)

    r = await client.post(
        "/api/v1/auth/apple/link", json={"ticket": consulta["ticket"][0], "nonce": NONCE}
    )

    assert r.status_code == 403
    assert apple.canjes == []


async def test_link_then_unlink_revokes_and_empties_the_queue(
    client: AsyncClient, apple: AppleFalso
):
    """
    Given: Un usuario verificado con contraseña
    When: Confirma la contraseña, vincula Apple, la vuelve a confirmar y lo desvincula
    Then: Vinculado con el token cifrado; desvinculado, Apple revoca ese token y la cola
          queda vacía
    """
    email = "ana@example.com"
    datos = await create_authenticated_user(client, email, CLAVE, "Ana", "Lopez")
    await sql_en_la_bd_de_test("update users set email_verified = true where email = :e", e=email)
    set_auth_cookies(client, datos["cookies"])
    csrf = {"X-CSRF-Token": client.cookies.get("csrf_token", "")}

    assert (
        await client.post("/api/v1/auth/reauthenticate", json={"password": CLAVE}, headers=csrf)
    ).status_code == 200
    consulta = await _vuelta(client, state="link:" + "d" * 32)
    vinculo = await client.post(
        "/api/v1/auth/apple/link",
        json={"ticket": consulta["ticket"][0], "nonce": NONCE},
        headers=csrf,
    )
    assert vinculo.status_code == 200, vinculo.text
    assert [(p, s) for p, s, _, _ in await _vinculos(email)] == [("apple", "apple-sub-1")]

    assert (
        await client.post("/api/v1/auth/reauthenticate", json={"password": CLAVE}, headers=csrf)
    ).status_code == 200
    r = await client.delete("/api/v1/auth/apple/unlink", headers=csrf)

    assert r.status_code == 200, r.text
    assert await _vinculos(email) == []
    assert apple.revocados == [("apple-refresh-1", SERVICES_ID)]
    assert await _cola() == 0


async def test_unlink_when_apple_fails_keeps_the_revocation_queued(
    client: AsyncClient, apple: AppleFalso
):
    """
    Given: Un usuario con Apple vinculado, y Apple que no revoca
    When: Lo desvincula con la marca
    Then: 200 y desvinculado; la revocación queda en la cola para el reintento
    """
    email = "ana@example.com"
    datos = await create_authenticated_user(client, email, CLAVE, "Ana", "Lopez")
    await sql_en_la_bd_de_test("update users set email_verified = true where email = :e", e=email)
    set_auth_cookies(client, datos["cookies"])
    csrf = {"X-CSRF-Token": client.cookies.get("csrf_token", "")}
    await client.post("/api/v1/auth/reauthenticate", json={"password": CLAVE}, headers=csrf)
    consulta = await _vuelta(client, state="link:" + "e" * 32)
    await client.post(
        "/api/v1/auth/apple/link",
        json={"ticket": consulta["ticket"][0], "nonce": NONCE},
        headers=csrf,
    )
    apple.falla_la_revocacion = True

    await client.post("/api/v1/auth/reauthenticate", json={"password": CLAVE}, headers=csrf)
    r = await client.delete("/api/v1/auth/apple/unlink", headers=csrf)

    assert r.status_code == 200, r.text
    assert await _vinculos(email) == []
    assert await _cola() == 1


async def test_unlink_with_apple_down_then_relink_the_retry_does_not_revoke(
    client: AsyncClient, apple: AppleFalso
):
    """
    Given: Un Apple desvinculado con Apple caído (la revocación en la cola) y vuelto a
           vincular después
    When: Pasa el reintento, con Apple ya funcionando
    Then: No lo revoca (cortaría el vínculo nuevo): la fila sale de la cola sin llamar
    """
    import contextlib
    from datetime import timedelta

    from src.config.dependencies import get_db_session
    from src.modules.user.application.services.reintenta_las_revocaciones import (
        ReintentaLasRevocaciones,
    )
    from src.modules.user.infrastructure.persistence.sqlalchemy.unit_of_work import (
        SQLAlchemyUnitOfWork,
    )
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
    from tests.unit.modules.user.apple_de_prueba import cifrado as cifrado_de_prueba

    email = "ana@example.com"
    datos = await create_authenticated_user(client, email, CLAVE, "Ana", "Lopez")
    await sql_en_la_bd_de_test("update users set email_verified = true where email = :e", e=email)
    set_auth_cookies(client, datos["cookies"])
    csrf = {"X-CSRF-Token": client.cookies.get("csrf_token", "")}

    async def _vincula(letra: str) -> None:
        await client.post("/api/v1/auth/reauthenticate", json={"password": CLAVE}, headers=csrf)
        consulta = await _vuelta(client, state="link:" + letra * 32)
        r = await client.post(
            "/api/v1/auth/apple/link",
            json={"ticket": consulta["ticket"][0], "nonce": NONCE},
            headers=csrf,
        )
        assert r.status_code == 200, r.text

    await _vincula("1")
    apple.falla_la_revocacion = True
    await client.post("/api/v1/auth/reauthenticate", json={"password": CLAVE}, headers=csrf)
    assert (await client.delete("/api/v1/auth/apple/unlink", headers=csrf)).status_code == 200
    assert await _cola() == 1
    await _vincula("2")
    apple.falla_la_revocacion = False

    override = app.dependency_overrides[get_db_session]
    async with contextlib.aclosing(override()) as sesiones:
        async for sesion in sesiones:
            servicio = ReintentaLasRevocaciones(
                SQLAlchemyUnitOfWork(sesion),
                apple,
                cifrado_de_prueba(),
                reloj=lambda: ahora_utc_sin_zona() + timedelta(hours=1),
            )
            resumen = await servicio.procesa(await servicio.reclama())
            break

    assert resumen.omitidas == 1
    assert apple.revocados == []
    assert await _cola() == 0


async def test_passwordless_google_account_links_and_unlinks_apple_with_the_emailed_code(
    client: AsyncClient, apple: AppleFalso, mock_external_services
):
    """
    Given: Una cuenta creada con Google (sin contraseña)
    When: Vincula Apple sin la marca; luego pide el código del correo, lo canjea en
          /auth/reauthenticate y vincula; y otra vez código y marca para desvincular
    Then: Sin la marca, 403 REAUTHENTICATION_REQUIRED (ADR-061); con la del código, 200
          al vincular y al desvincular; le queda Google, Apple se revoca y la cola, vacía
    """
    email = "solo.google@example.com"
    google = AsyncMock()
    google.exchange_code_for_user_info.return_value = GoogleUserInfo(
        google_user_id="g-1",
        email=email,
        first_name="Ana",
        last_name="Lopez",
        email_verified=True,
        picture_url=None,
    )
    app.dependency_overrides[get_google_oauth_service] = lambda: google
    correo = mock_external_services

    async def _marca_con_el_codigo(csrf: dict) -> None:
        pide = await client.post("/api/v1/auth/reauthenticate/code", headers=csrf)
        assert pide.status_code == 202, pide.text
        codigo = correo.send_reauthentication_code.await_args.args[2]
        canje = await client.post(
            "/api/v1/auth/reauthenticate", json={"code": codigo}, headers=csrf
        )
        assert canje.status_code == 200, canje.text

    try:
        entra = await client.post(
            "/api/v1/auth/google", json={"authorization_code": "c", "code_verifier": "v" * 43}
        )
        assert entra.status_code == 200, entra.text
        csrf = {"X-CSRF-Token": client.cookies.get("csrf_token", "")}
        # Una cuenta nueva de Google acepta los términos antes de usar la app
        acepta = await client.post("/api/v1/users/me/accept-terms", headers=csrf)
        assert acepta.status_code == 200, acepta.text
        consulta = await _vuelta(client, state="link:" + "a" * 32)
        sin_marca = await client.post(
            "/api/v1/auth/apple/link",
            json={"ticket": consulta["ticket"][0], "nonce": NONCE},
            headers=csrf,
        )
        assert sin_marca.status_code == 403, sin_marca.text
        assert sin_marca.json()["error_code"] == "REAUTHENTICATION_REQUIRED"

        await _marca_con_el_codigo(csrf)
        consulta = await _vuelta(client, state="link:" + "e" * 32)
        vinculo = await client.post(
            "/api/v1/auth/apple/link",
            json={"ticket": consulta["ticket"][0], "nonce": NONCE},
            headers=csrf,
        )
        assert vinculo.status_code == 200, vinculo.text

        await _marca_con_el_codigo(csrf)
        r = await client.delete("/api/v1/auth/apple/unlink", headers=csrf)
    finally:
        app.dependency_overrides.pop(get_google_oauth_service, None)

    assert r.status_code == 200, r.text
    assert [p for p, _, _, _ in await _vinculos(email)] == ["google"]
    assert apple.revocados == [("apple-refresh-1", SERVICES_ID)]
    assert await _cola() == 0


@pytest.mark.parametrize(
    ("ruta", "cuerpo"),
    [
        ("/api/v1/auth/apple/callback", {"data": {"code": "c", "state": STATE}}),
        ("/api/v1/auth/apple/app-callback", {"data": {"code": "c", "state": STATE + ".app"}}),
        ("/api/v1/auth/apple", {"json": {"ticket": "t", "nonce": NONCE}}),
        ("/api/v1/auth/apple/native", {"json": {"authorization_code": "c", "nonce": NONCE}}),
    ],
)
async def test_public_apple_routes_with_apple_disabled_answer_404(
    client: AsyncClient, monkeypatch, ruta, cuerpo
):
    """
    Given: Apple apagado (sin sus variables)
    When: Una ruta pública de Apple, sin CSRF
    Then: 404
    """
    monkeypatch.setattr(type(settings), "apple_habilitado", property(lambda s: False))

    r = await client.post(ruta, **cuerpo)

    assert r.status_code == 404
