"""
Los tests nunca llaman a Apple ni a Google, lleve lo que lleve el .env local.

Como con el correo y los avisos al móvil (4 dic 2026), tests/conftest.py vacía todas las
variables de «Iniciar sesión con Apple» y las credenciales de Google antes de que settings
las lea. Aquí se comprueba con la red de httpx cortada (`salidas_a_la_red`): la revocación
de los tokens de Apple al borrar la propia cuenta y el canje del código de Google no salen.
Los tests que los necesitan encendidos se ponen su propia configuración falsa.
"""

import os
from unittest.mock import MagicMock

import pytest

from src.config.dependencies import (
    get_apple_sign_in_service,
    get_buzon_de_la_app,
    get_cifrado_de_secretos,
)
from src.config.settings import settings
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.remata_el_borrado import (
    CuentaBorrada,
    PorQuien,
    RemataElBorrado,
)
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.external.google_oauth_service import GoogleOAuthService
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.infrastructure.email.email_service import EmailService

CLAVES_DE_APPLE_Y_GOOGLE = (
    "APPLE_TEAM_ID",
    "APPLE_KEY_ID",
    "APPLE_PRIVATE_KEY",
    "APPLE_SERVICES_ID",
    "APPLE_BUNDLE_ID",
    "APPLE_REDIRECT_URI",
    "APPLE_TOKEN_KEY",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
)


def _client_id() -> str:
    """El de la web de la configuración (vacío en los tests, que lo apagan) o uno de ejemplo:
    con Apple encendido, la revocación solo sale con un client id suyo."""
    return settings.APPLE_SERVICES_ID or "com.ejemplo.web"


def _revocaciones_como_las_monta_la_app() -> IntentaLasRevocaciones:
    """Con el servicio de Apple y el cifrado que da la configuración (None, apagado)."""
    return IntentaLasRevocaciones(
        InMemoryUnitOfWork(), get_apple_sign_in_service(), get_cifrado_de_secretos()
    )


def _revocacion_encolada() -> RevocacionPendiente:
    """Un token encolado al borrar la cuenta, cifrado con el cifrado activo si lo hay."""
    cifrado = get_cifrado_de_secretos()
    token = (
        cifrado.cifra("refresh-de-apple", contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
        if cifrado is not None
        else "token-cifrado"
    )
    return RevocacionPendiente.encola(token, _client_id(), subject="apple-sub")


@pytest.mark.parametrize("clave", CLAVES_DE_APPLE_Y_GOOGLE)
def test_the_test_suite_has_no_apple_or_google_secret(clave):
    """
    Given: Los tests (conftest.py), con lo que lleve el .env local
    When: Se mira la variable en el entorno
    Then: Vacía
    """
    assert os.environ.get(clave) == ""


def test_the_test_suite_has_apple_and_google_off():
    """
    Given: La configuración de la app en los tests
    When: Se mira Apple y Google
    Then: Apple apagado (sin servicio ni cifrado) y Google sin credenciales
    """
    assert settings.apple_habilitado is False
    assert get_apple_sign_in_service() is None
    assert get_cifrado_de_secretos() is None
    assert settings.GOOGLE_CLIENT_ID == ""
    assert settings.GOOGLE_CLIENT_SECRET == ""


async def test_deleting_the_own_account_never_calls_apple(salidas_a_la_red):
    """
    Given: Rematar el borrado de la propia cuenta con un token de Apple encolado, con la
        revocación, el correo y el buzón como los monta la app (sin mock)
    When: Se remata
    Then: Ningún intento de salir a la red (ni Apple ni el correo)
    """
    remata = RemataElBorrado(
        email_service=EmailService(),
        buzon=get_buzon_de_la_app(),
        security_audit=MagicMock(),
        revocaciones=_revocaciones_como_las_monta_la_app(),
    )
    borrada = CuentaBorrada(
        user_id=UserId.generate(),
        destino="ana@example.com",
        nombre="Ana",
        borradas={},
        encoladas=(_revocacion_encolada(),),
    )

    await remata.remata(borrada, por=PorQuien.DUENO)

    assert salidas_a_la_red == []


async def test_a_fresh_apple_token_is_never_revoked_against_apple(salidas_a_la_red):
    """
    Given: Un refresh token de Apple recién canjeado y rechazado
    When: Se intenta revocar al momento
    Then: False y ningún intento de salir a la red
    """
    identidad = IdentidadExterna(
        provider=OAuthProvider.APPLE,
        subject="apple-sub",
        email=None,
        email_verified=False,
        first_name="",
        last_name="",
        refresh_token="refresh-de-apple",
        client_id=_client_id(),
    )

    revocado = await _revocaciones_como_las_monta_la_app().revoca_el_token_fresco(identidad)

    assert salidas_a_la_red == []
    assert revocado is False


async def test_the_google_code_exchange_never_calls_google(salidas_a_la_red):
    """
    Given: El adaptador de Google tal como lo monta la app
    When: Se canjea un código
    Then: ValueError y ningún intento de salir a la red
    """
    with pytest.raises(ValueError):
        await GoogleOAuthService().exchange_code_for_user_info("code", code_verifier="v" * 43)

    assert salidas_a_la_red == []
