"""
Las preferencias por los caminos que no pasan por la ruta de preferencias (ADR-064), con
Apple falso (nada sale a la red):

    #   caso                                                     | resultado
    ----|------------------------------------------------------|----------------------------
    N1  alta desde la hoja nativa de iOS con `language: en`    | la cuenta, en inglés
    B1  el administrador borra una cuenta con idioma y zona    | las dos columnas, a NULL
    B2  Apple avisa account-delete de una cuenta solo de Apple | las dos columnas, a NULL
"""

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
    TipoDeAvisoDeApple,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.conftest import create_authenticated_user, set_auth_cookies, sql_en_la_bd_de_test
from tests.integration.api.v1.test_codigo_y_avisos_de_apple import _Lector
from tests.unit.modules.user.apple_de_prueba import NONCE, AppleFalso, cifrado

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

CLAVE = "V@l1dP@ss123!"
PREFERENCIAS = "/api/v1/users/me/preferences"


@pytest.fixture
def apple(monkeypatch):
    """Apple encendido con un servicio falso, el cifrado de prueba y un lector de avisos."""
    falso, lector = AppleFalso(), _Lector()
    monkeypatch.setattr(type(settings), "apple_habilitado", property(lambda s: True))
    buzon = AsyncMock()
    buzon.send.return_value = True
    proveedores = {
        get_apple_sign_in_service: lambda: falso,
        get_cifrado_de_secretos: cifrado,
        get_lector_de_avisos_de_apple: lambda: lector,
        get_buzon_de_la_app: lambda: buzon,
    }
    app.dependency_overrides.update(proveedores)
    limiter.reset()
    yield falso, lector
    for proveedor in proveedores:
        app.dependency_overrides.pop(proveedor, None)
    limiter.reset()


async def _preferencias(user_id: str) -> tuple:
    resultado = await sql_en_la_bd_de_test(
        "select language, time_zone, anonymized_at is not null from users where id = :id",
        id=user_id,
    )
    return tuple(resultado.one())


def _csrf(client: AsyncClient) -> dict:
    return {"X-CSRF-Token": client.cookies.get("csrf_token", "")}


async def test_native_apple_sign_up_stores_the_app_language(client: AsyncClient, apple):
    """
    N1. Given: Nadie con el correo que da Apple
    When: Entra desde la hoja nativa de iOS con `language: en`
    Then: 200, cuenta nueva en inglés y sin zona
    """
    r = await client.post(
        "/api/v1/auth/apple/native",
        json={"authorization_code": "n-1", "nonce": NONCE, "language": "en"},
    )

    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is True
    assert await _preferencias(r.json()["user"]["id"]) == ("en", None, False)


async def test_admin_deletion_clears_the_preferences(client: AsyncClient):
    """
    B1. Given: Una cuenta con idioma y zona
    When: Un administrador la borra (se anonimiza)
    Then: 204, y las dos columnas a NULL
    """
    admin = await create_authenticated_user(client, "pref_admin@example.com", CLAVE, "Ad", "Min")
    await sql_en_la_bd_de_test(
        "update users set is_admin = true where email = 'pref_admin@example.com'"
    )
    objetivo = await create_authenticated_user(
        client, "pref_objetivo@example.com", CLAVE, "Ob", "Jetivo"
    )
    set_auth_cookies(client, objetivo["cookies"])
    cambio = await client.patch(
        PREFERENCIAS, json={"language": "en", "time_zone": "Asia/Tokyo"}, headers=_csrf(client)
    )
    assert cambio.status_code == 200, cambio.text

    set_auth_cookies(client, admin["cookies"])
    r = await client.delete(f"/api/v1/admin/users/{objetivo['user']['id']}", headers=_csrf(client))

    assert r.status_code == 204, r.text
    assert await _preferencias(objetivo["user"]["id"]) == (None, None, True)


async def test_apple_account_delete_clears_the_preferences(client: AsyncClient, apple):
    """
    B2. Given: Una cuenta creada con Apple (su única forma de entrar), con idioma y zona
    When: Apple avisa account-delete
    Then: 200, cuenta anonimizada y las dos columnas a NULL
    """
    _, lector = apple
    vuelta = await client.post(
        "/api/v1/auth/apple/callback", data={"code": "code-1", "state": "login:" + "c" * 32}
    )
    ticket = parse_qs(urlsplit(vuelta.headers["location"]).query)["ticket"][0]
    entra = await client.post(
        "/api/v1/auth/apple", json={"ticket": ticket, "nonce": NONCE, "language": "en"}
    )
    assert entra.status_code == 200, entra.text
    user_id = entra.json()["user"]["id"]
    acepta = await client.post("/api/v1/users/me/accept-terms", headers=_csrf(client))
    assert acepta.status_code == 200, acepta.text
    cambio = await client.patch(
        PREFERENCIAS, json={"time_zone": "Asia/Tokyo"}, headers=_csrf(client)
    )
    assert cambio.status_code == 200, cambio.text
    assert await _preferencias(user_id) == ("en", "Asia/Tokyo", False)
    lector.aviso = AvisoDeApple(
        tipo=TipoDeAvisoDeApple.CUENTA_BORRADA,
        subject="apple-sub-1",
        ocurrio=ahora_utc_sin_zona(),
    )
    client.cookies.clear()

    r = await client.post("/api/v1/auth/apple/notifications", json={"payload": "jwt-de-apple"})

    assert r.status_code == 200, r.text
    assert await _preferencias(user_id) == (None, None, True)
