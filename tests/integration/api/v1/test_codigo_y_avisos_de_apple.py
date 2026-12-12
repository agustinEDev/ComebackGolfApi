"""
El código por correo de las cuentas sin contraseña (ADR-061) y los avisos de servidor a
servidor de Apple (ADR-062), de punta a punta, con un Apple falso (nada sale a la red) y la
sesión como la de producción.

  K1 cuenta solo de Apple: código → marca → el mismo código otra vez, 400; con contraseña,
     409 ACCOUNT_HAS_PASSWORD; sin CSRF, 403
  K2 cuenta solo de Apple: borrar la cuenta con el código de borrado, y Apple revocado
  K3 reenvío de Apple desactivado: el código, 409 REAUTHENTICATION_EMAIL_UNREACHABLE
  K4 sin contraseña y sin la marca: vincular y desvincular Google y Apple, 403
  K5 sin contraseña con Google y Apple: desvincular Google con la marca del código
  N1 consent-revoked: sin CSRF, 200; vínculo fuera, sesiones cerradas, cuenta intacta,
     token revocado, correo de Apple quitado; repetido, 200 igual
  N1b account-delete de una cuenta solo de Apple: borrada como la borra su dueño
  N2 email-disabled: 200 y apuntado en el vínculo; email-enabled lo borra
  N3 aviso inválido: 400 APPLE_NOTIFICATION_INVALID; nada cambia
  N4 Apple apagado: 404
"""

from datetime import timedelta
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import AsyncClient

from main import app
from src.config.dependencies import (
    get_apple_sign_in_service,
    get_buzon_de_la_app,
    get_cifrado_de_secretos,
    get_lector_de_avisos_de_apple,
)
from src.config.rate_limit import limiter
from src.config.settings import settings
from src.modules.user.application.ports.notificaciones_de_apple_port import (
    AvisoDeApple,
    AvisoDeAppleInvalidoError,
    ILectorDeAvisosDeApple,
    TipoDeAvisoDeApple,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.conftest import create_authenticated_user, set_auth_cookies, sql_en_la_bd_de_test
from tests.unit.modules.user.apple_de_prueba import NONCE, SERVICES_ID, AppleFalso, cifrado

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("sesion_como_en_produccion")]

CLAVE = "V@l1dP@ss123!"
AVISOS = "/api/v1/auth/apple/notifications"
_SIGUE_SIN_ANONIMIZAR = (
    "select count(*) from users where email = 'ana@example.com' and anonymized_at is null"
)


class _Lector(ILectorDeAvisosDeApple):
    """El lector de avisos con el aviso que diga el test (la firma la prueba su unitario)."""

    def __init__(self):
        self.aviso: AvisoDeApple | None = None

    async def lee(self, payload: str) -> AvisoDeApple:
        if self.aviso is None:
            raise AvisoDeAppleInvalidoError("Invalid Apple notification")
        return self.aviso


@pytest.fixture
def apple(monkeypatch):
    """Apple encendido con un servicio falso, el cifrado de prueba y un lector de avisos."""
    falso, lector = AppleFalso(), _Lector()
    monkeypatch.setattr(type(settings), "apple_habilitado", property(lambda s: True))
    app.dependency_overrides[get_apple_sign_in_service] = lambda: falso
    app.dependency_overrides[get_cifrado_de_secretos] = cifrado
    app.dependency_overrides[get_lector_de_avisos_de_apple] = lambda: lector
    # El buzón de la app, sin salir a ningún sitio (lo usan los borrados)
    buzon = AsyncMock()
    buzon.send.return_value = True
    app.dependency_overrides[get_buzon_de_la_app] = lambda: buzon
    limiter.reset()
    yield falso, lector
    for proveedor in (
        get_apple_sign_in_service,
        get_cifrado_de_secretos,
        get_lector_de_avisos_de_apple,
        get_buzon_de_la_app,
    ):
        app.dependency_overrides.pop(proveedor, None)
    limiter.reset()


async def _solo_apple(client: AsyncClient) -> dict:
    """Una cuenta creada con Apple por la vuelta, con sus cookies y su CSRF."""
    r = await client.post(
        "/api/v1/auth/apple/callback", data={"code": "code-1", "state": "login:" + "c" * 32}
    )
    assert r.status_code == 303, r.text
    ticket = parse_qs(urlsplit(r.headers["location"]).query)["ticket"][0]
    entra = await client.post("/api/v1/auth/apple", json={"ticket": ticket, "nonce": NONCE})
    assert entra.status_code == 200, entra.text
    csrf = {"X-CSRF-Token": client.cookies.get("csrf_token", "")}
    acepta = await client.post("/api/v1/users/me/accept-terms", headers=csrf)
    assert acepta.status_code == 200, acepta.text
    return csrf


async def _uno(sentencia: str, **parametros):
    return (await sql_en_la_bd_de_test(sentencia, **parametros)).scalar_one_or_none()


async def test_k1_passwordless_code_leaves_the_mark_once(
    client: AsyncClient, apple, mock_external_services, monkeypatch
):
    """
    Given: Una cuenta creada con Apple (sin contraseña)
    When: Pide el código sin la cabecera CSRF con el CSRF de verdad (TEST_CSRF: en los tests
          de integración el middleware está apagado salvo con ella, como en
          test_link_without_csrf_is_refused), luego con la cabecera; lo canjea y lo vuelve
          a canjear
    Then: Sin CSRF 403; 202 con expires_in 600 y el código solo en el correo; 200 con la
          marca; el segundo canje 400 INVALID_REAUTHENTICATION_CODE
    """
    csrf = await _solo_apple(client)

    monkeypatch.setenv("TEST_CSRF", "true")
    sin_cabecera = await client.post("/api/v1/auth/reauthenticate/code")
    monkeypatch.delenv("TEST_CSRF")
    assert sin_cabecera.status_code == 403, sin_cabecera.text
    assert sin_cabecera.json()["error_code"] == "CSRF_VALIDATION_FAILED"
    pide = await client.post("/api/v1/auth/reauthenticate/code", headers=csrf)
    assert pide.status_code == 202, pide.text
    assert pide.json()["expires_in"] == 600
    codigo = mock_external_services.send_reauthentication_code.await_args.args[2]
    assert codigo not in pide.text

    canje = await client.post("/api/v1/auth/reauthenticate", json={"code": codigo}, headers=csrf)
    assert canje.status_code == 200, canje.text
    assert any(c.startswith("reauth_token=") for c in canje.headers.get_list("set-cookie"))

    otra = await client.post("/api/v1/auth/reauthenticate", json={"code": codigo}, headers=csrf)
    assert otra.status_code == 400
    assert otra.json()["error_code"] == "INVALID_REAUTHENTICATION_CODE"


async def test_k1b_an_account_with_password_cannot_ask_for_the_code(client: AsyncClient, apple):
    """Given una cuenta con contraseña / When pide el código / Then 409 ACCOUNT_HAS_PASSWORD."""
    datos = await create_authenticated_user(client, "con.clave@example.com", CLAVE, "Ana", "Lopez")
    set_auth_cookies(client, datos["cookies"])
    csrf = {"X-CSRF-Token": client.cookies.get("csrf_token", "")}

    r = await client.post("/api/v1/auth/reauthenticate/code", headers=csrf)

    assert r.status_code == 409, r.text
    assert r.json()["error_code"] == "ACCOUNT_HAS_PASSWORD"


async def test_k2_apple_only_account_deletes_itself_with_the_emailed_code(
    client: AsyncClient, apple, mock_external_services
):
    """
    Given: Una cuenta creada con Apple (sin contraseña ni otro proveedor)
    When: Pide el código de borrado y confirma con él
    Then: deleted; sin vínculo; Apple revoca su token y la cola queda vacía
    """
    falso, _ = apple
    csrf = await _solo_apple(client)
    pide = await client.post("/api/v1/users/me/deletion-code", headers=csrf)
    assert pide.status_code == 202, pide.text
    codigo = mock_external_services.send_account_deletion_code.await_args.args[2]

    r = await client.post("/api/v1/users/me/delete", json={"code": codigo}, headers=csrf)

    assert r.status_code == 200, r.text
    assert r.json() == {"result": "deleted"}
    assert await _uno("select count(*) from user_oauth_accounts") == 0
    assert falso.revocados == [("apple-refresh-1", SERVICES_ID)]
    assert await _uno("select count(*) from apple_revocations_pending") == 0


async def test_n1_consent_revoked_unlinks_closes_sessions_emails_and_keeps_the_account(
    client: AsyncClient, apple, mock_external_services
):
    """
    Given: Una cuenta creada con Apple, con su sesión
    When: Apple avisa (sin CSRF ni sesión) consent-revoked, dos veces
    Then: 200 {"status": "ok"} las dos; sin vínculo; sus sesiones revocadas; la cuenta
          sigue (no anonimizada); su token revocado y la cola vacía; un correo de Apple
          quitado, que le dice que cree una contraseña
    """
    falso, lector = apple
    await _solo_apple(client)
    lector.aviso = AvisoDeApple(
        tipo=TipoDeAvisoDeApple.PERMISO_RETIRADO,
        subject="apple-sub-1",
        ocurrio=ahora_utc_sin_zona(),
    )
    client.cookies.clear()

    for _ in range(2):
        r = await client.post(AVISOS, json={"payload": "jwt-de-apple"})
        assert r.status_code == 200, r.text
        assert r.json() == {"status": "ok"}

    assert await _uno("select count(*) from user_oauth_accounts") == 0
    assert await _uno("select count(*) from refresh_tokens where revoked = false") == 0
    assert await _uno(_SIGUE_SIN_ANONIMIZAR) == 1
    assert falso.revocados == [("apple-refresh-1", SERVICES_ID)]
    assert await _uno("select count(*) from apple_revocations_pending") == 0
    aviso = mock_external_services.send_apple_sign_in_stopped_notice
    aviso.assert_awaited_once()
    assert aviso.await_args.kwargs == {"has_password": False, "has_google": False}


async def test_n1b_account_delete_of_an_apple_only_account_deletes_it(
    client: AsyncClient, apple, mock_external_services
):
    """
    Given: Una cuenta creada con Apple (su única forma de entrar), que nada retiene
    When: Apple avisa account-delete
    Then: 200; la cuenta anonimizada como cuando la borra su dueño; sin vínculo; su token
          revocado; el correo de cuenta eliminada, no el de Apple quitado
    """
    falso, lector = apple
    await _solo_apple(client)
    lector.aviso = AvisoDeApple(
        tipo=TipoDeAvisoDeApple.CUENTA_BORRADA,
        subject="apple-sub-1",
        ocurrio=ahora_utc_sin_zona(),
    )
    client.cookies.clear()

    r = await client.post(AVISOS, json={"payload": "jwt-de-apple"})

    assert r.status_code == 200, r.text
    assert await _uno(_SIGUE_SIN_ANONIMIZAR) == 0
    assert await _uno("select count(*) from users where anonymized_at is not null") == 1
    assert await _uno("select count(*) from user_oauth_accounts") == 0
    assert falso.revocados == [("apple-refresh-1", SERVICES_ID)]
    mock_external_services.send_account_deleted_notice.assert_awaited_once()
    mock_external_services.send_apple_sign_in_stopped_notice.assert_not_awaited()


async def test_n1c_account_delete_with_a_pending_request_withdraws_it(
    client: AsyncClient, apple, mock_external_services
):
    """
    Given: Una cuenta solo de Apple con su solicitud pendiente en el torneo privado de Luis
    When: Apple avisa account-delete
    Then: 200; la cuenta anonimizada y su solicitud retirada (CANCELLED) (11 dic 2026)
    """
    from tests.conftest import create_authenticated_user
    from tests.integration.api.v1.test_enlaces_de_invitacion_endpoints import (
        ENLACES,
        _enlace,
        _torneo,
    )

    _falso, lector = apple
    csrf_de_apple = await _solo_apple(client)
    # Con su género: sin él, el enlace no le deja pedir (GENDER_REQUIRED)
    await sql_en_la_bd_de_test("update users set gender = 'MALE' where gender is null")
    cookies_de_apple = dict(client.cookies)
    luis = await create_authenticated_user(
        client, "apple_req_luis@example.com", "P@ssw0rd123!", "Luis", "Org"
    )
    torneo = await _torneo(client, luis)
    enlace = await _enlace(client, luis, "COMPETITION", torneo["id"])
    encendida = await client.post(
        f"{ENLACES}/{enlace['id']}/approval",
        json={"requires_approval": True},
        headers={"X-CSRF-Token": luis["cookies"].get("csrf_token", "")},
    )
    assert encendida.status_code == 200, encendida.text
    client.cookies.clear()
    client.cookies.update(cookies_de_apple)
    pedida = await client.post(f"{ENLACES}/{enlace['token']}/join", headers=csrf_de_apple)
    assert pedida.json()["pending_approval"] is True, pedida.text
    lector.aviso = AvisoDeApple(
        tipo=TipoDeAvisoDeApple.CUENTA_BORRADA,
        subject="apple-sub-1",
        ocurrio=ahora_utc_sin_zona(),
    )
    client.cookies.clear()

    r = await client.post(AVISOS, json={"payload": "jwt-de-apple"})

    assert r.status_code == 200, r.text
    assert await _uno("select count(*) from users where anonymized_at is not null") == 1
    estado = await _uno(
        "select status from enrollments where competition_id = :c and user_id <> :luis",
        c=torneo["id"],
        luis=luis["user"]["id"],
    )
    assert estado == "CANCELLED"


async def test_k3_relay_disabled_account_cannot_get_the_code(client: AsyncClient, apple):
    """
    Given: Una cuenta creada con Apple cuyo correo Apple ya no reenvía (email-disabled)
    When: Pide el código
    Then: 409 REAUTHENTICATION_EMAIL_UNREACHABLE
    """
    _, lector = apple
    csrf = await _solo_apple(client)
    lector.aviso = AvisoDeApple(
        TipoDeAvisoDeApple.CORREO_DESACTIVADO, "apple-sub-1", ahora_utc_sin_zona()
    )
    assert (await client.post(AVISOS, json={"payload": "a"})).status_code == 200

    r = await client.post("/api/v1/auth/reauthenticate/code", headers=csrf)

    assert r.status_code == 409, r.text
    assert r.json()["error_code"] == "REAUTHENTICATION_EMAIL_UNREACHABLE"


async def test_k4_passwordless_link_and_unlink_without_the_mark_are_403(client: AsyncClient, apple):
    """
    Given: Una cuenta creada con Apple (sin contraseña), sin la marca
    When: Vincula Google, desvincula Google, vincula Apple y desvincula Apple
    Then: 403 REAUTHENTICATION_REQUIRED en las cuatro (ADR-061); nada cambia
    """
    csrf = await _solo_apple(client)
    await sql_en_la_bd_de_test(
        "insert into user_oauth_accounts (id, user_id, provider, provider_user_id, "
        "provider_email, created_at) select gen_random_uuid()::text, id, 'google', 'g-1', "
        "email, now() from users where email = 'ana@example.com'"
    )
    vuelta = await client.post(
        "/api/v1/auth/apple/callback", data={"code": "code-2", "state": "link:" + "f" * 32}
    )
    ticket = parse_qs(urlsplit(vuelta.headers["location"]).query)["ticket"][0]

    respuestas = [
        await client.post(
            "/api/v1/auth/google/link",
            json={"authorization_code": "c", "code_verifier": "v" * 43},
            headers=csrf,
        ),
        await client.delete("/api/v1/auth/google/unlink", headers=csrf),
        await client.post(
            "/api/v1/auth/apple/link", json={"ticket": ticket, "nonce": NONCE}, headers=csrf
        ),
        await client.delete("/api/v1/auth/apple/unlink", headers=csrf),
    ]

    for r in respuestas:
        assert r.status_code == 403, r.text
        assert r.json()["error_code"] == "REAUTHENTICATION_REQUIRED"
    assert await _uno("select count(*) from user_oauth_accounts") == 2


async def test_k5_passwordless_google_and_apple_unlinks_google_with_the_code(
    client: AsyncClient, apple, mock_external_services
):
    """
    Given: Una cuenta sin contraseña con Apple y Google
    When: Pide el código, lo canjea y desvincula Google
    Then: 200; le queda Apple
    """
    csrf = await _solo_apple(client)
    await sql_en_la_bd_de_test(
        "insert into user_oauth_accounts (id, user_id, provider, provider_user_id, "
        "provider_email, created_at) select gen_random_uuid()::text, id, 'google', 'g-1', "
        "email, now() from users where email = 'ana@example.com'"
    )
    assert (await client.post("/api/v1/auth/reauthenticate/code", headers=csrf)).status_code == 202
    codigo = mock_external_services.send_reauthentication_code.await_args.args[2]
    canje = await client.post("/api/v1/auth/reauthenticate", json={"code": codigo}, headers=csrf)
    assert canje.status_code == 200, canje.text

    r = await client.delete("/api/v1/auth/google/unlink", headers=csrf)

    assert r.status_code == 200, r.text
    assert await _uno("select string_agg(provider, ',') from user_oauth_accounts") == "apple"


async def test_n2_email_disabled_is_recorded_and_enabled_clears_it(client: AsyncClient, apple):
    """
    Given: Una cuenta creada con Apple
    When: Apple avisa email-disabled y luego email-enabled
    Then: 200 las dos; se apunta desde cuándo y luego se borra; el vínculo sigue
    """
    _, lector = apple
    await _solo_apple(client)
    ahora = ahora_utc_sin_zona()
    lector.aviso = AvisoDeApple(TipoDeAvisoDeApple.CORREO_DESACTIVADO, "apple-sub-1", ahora)

    assert (await client.post(AVISOS, json={"payload": "a"})).status_code == 200
    assert await _uno("select email_relay_disabled_at from user_oauth_accounts") is not None

    lector.aviso = AvisoDeApple(
        TipoDeAvisoDeApple.CORREO_ACTIVADO, "apple-sub-1", ahora + timedelta(minutes=1)
    )
    assert (await client.post(AVISOS, json={"payload": "b"})).status_code == 200
    assert await _uno("select email_relay_disabled_at from user_oauth_accounts") is None
    assert await _uno("select count(*) from user_oauth_accounts") == 1


async def test_n3_an_invalid_notification_is_400_and_changes_nothing(client: AsyncClient, apple):
    """Given un aviso que no vale / When llega / Then 400 APPLE_NOTIFICATION_INVALID; nada cambia."""
    await _solo_apple(client)

    r = await client.post(AVISOS, json={"payload": "no-es-de-apple"})

    assert r.status_code == 400
    assert r.json()["error_code"] == "APPLE_NOTIFICATION_INVALID"
    assert await _uno("select count(*) from user_oauth_accounts") == 1


async def test_n3b_an_unknown_subject_is_200(client: AsyncClient, apple):
    """Given un aviso válido de un sub que no conocemos / When llega / Then 200 igual."""
    _, lector = apple
    lector.aviso = AvisoDeApple(TipoDeAvisoDeApple.PERMISO_RETIRADO, "nadie", ahora_utc_sin_zona())

    r = await client.post(AVISOS, json={"payload": "jwt"})

    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


async def test_n4_with_apple_off_notifications_are_404(client: AsyncClient):
    """Given Apple apagado / When llega un aviso / Then 404."""
    r = await client.post(AVISOS, json={"payload": "jwt"})

    assert r.status_code == 404
