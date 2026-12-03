"""
Vincular y desvincular Google sin contraseña (ADR-061, decisión de Agustín del 3 dic 2026).

Tabla de casos:

| Cuenta sin contraseña               | Marca | Acción             | Resultado                     |
|-------------------------------------|-------|--------------------|-------------------------------|
| verificada                          | no    | vincular Google    | ReauthenticationRequired,     |
|                                     |       |                    | sin gastar el código          |
| verificada                          | sí    | vincular Google    | vinculado                     |
| Google + Apple                      | no    | desvincular Google | ReauthenticationRequired      |
| Google + Apple                      | sí    | desvincular Google | desvinculado (Apple queda)    |
| solo Google                         | sí    | desvincular Google | rechazado: única forma        |

La marca la deja /auth/reauthenticate con la contraseña o, sin ella, con el código del correo.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.dto.oauth_dto import (
    LinkGoogleAccountRequestDTO,
    UnlinkGoogleAccountRequestDTO,
)
from src.modules.user.application.ports.google_oauth_service_interface import GoogleUserInfo
from src.modules.user.application.use_cases.link_google_account_use_case import (
    LinkGoogleAccountUseCase,
    ReauthenticationRequiredError,
)
from src.modules.user.application.use_cases.unlink_google_account_use_case import (
    UnlinkGoogleAccountUseCase,
)
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.apple_de_prueba import cuenta

pytestmark = pytest.mark.asyncio


def _google(user, sub="g-1") -> UserOAuthAccount:
    return UserOAuthAccount.create(user.id, OAuthProvider.GOOGLE, sub, "ana@example.com")


def _apple(user) -> UserOAuthAccount:
    return UserOAuthAccount.create(user.id, OAuthProvider.APPLE, "apple-sub-1", "ana@example.com")


async def _con(uow, user, *vinculos):
    async with uow:
        await uow.users.save(user)
        for vinculo in vinculos:
            await uow.oauth_accounts.save(vinculo)
    return user


async def _proveedores(uow, user) -> set[OAuthProvider]:
    async with uow:
        return {v.provider for v in await uow.oauth_accounts.find_by_user_id(user.id)}


def _vincula(uow, google) -> LinkGoogleAccountUseCase:
    return LinkGoogleAccountUseCase(
        uow, google, security_audit=MagicMock(), email_service=AsyncMock()
    )


def _desvincula(uow) -> UnlinkGoogleAccountUseCase:
    return UnlinkGoogleAccountUseCase(uow, email_service=AsyncMock(), security_audit=MagicMock())


def _servicio_de_google() -> AsyncMock:
    google = AsyncMock()
    google.exchange_code_for_user_info.return_value = GoogleUserInfo(
        google_user_id="g-nuevo",
        email="ana@example.com",
        first_name="Ana",
        last_name="Lopez",
        email_verified=True,
    )
    return google


def _codigo_de_google() -> LinkGoogleAccountRequestDTO:
    return LinkGoogleAccountRequestDTO(authorization_code="code", code_verifier="v" * 43)


async def test_link_google_without_password_and_without_mark_is_refused_before_exchanging():
    """
    Given: Una cuenta sin contraseña (solo Apple), verificada, sin la marca
    When: Vincula Google
    Then: ReauthenticationRequiredError, sin gastar el código de Google
    """
    uow, google = InMemoryUnitOfWork(), _servicio_de_google()
    user = await _con(uow, cuenta(con_contrasena=False))

    with pytest.raises(ReauthenticationRequiredError):
        await _vincula(uow, google).execute(_codigo_de_google(), str(user.id), reautenticado=False)

    google.exchange_code_for_user_info.assert_not_awaited()
    assert await _proveedores(uow, user) == set()


async def test_link_google_without_password_with_the_code_mark_links():
    """
    Given: Una cuenta sin contraseña con la marca del código del correo
    When: Vincula Google
    Then: Vinculado
    """
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta(con_contrasena=False))

    await _vincula(uow, _servicio_de_google()).execute(
        _codigo_de_google(), str(user.id), reautenticado=True
    )

    assert await _proveedores(uow, user) == {OAuthProvider.GOOGLE}


async def test_unlink_google_without_password_and_without_mark_is_refused():
    """
    Given: Una cuenta sin contraseña con Google y Apple, sin la marca
    When: Desvincula Google
    Then: ReauthenticationRequiredError; los dos siguen
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    await _con(uow, user, _google(user), _apple(user))

    with pytest.raises(ReauthenticationRequiredError):
        await _desvincula(uow).execute(
            UnlinkGoogleAccountRequestDTO(user_id=str(user.id)), reautenticado=False
        )

    assert await _proveedores(uow, user) == {OAuthProvider.GOOGLE, OAuthProvider.APPLE}


async def test_unlink_google_without_password_but_with_apple_and_the_mark_is_allowed():
    """
    Given: Una cuenta sin contraseña con Google y Apple, y la marca del código del correo
    When: Desvincula Google
    Then: Desvinculado: Apple sigue siendo una forma de entrar
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    await _con(uow, user, _google(user), _apple(user))

    respuesta = await _desvincula(uow).execute(
        UnlinkGoogleAccountRequestDTO(user_id=str(user.id)), reautenticado=True
    )

    assert respuesta.provider == "google"
    assert await _proveedores(uow, user) == {OAuthProvider.APPLE}


async def test_unlink_google_only_account_with_the_mark_is_refused():
    """
    Given: Una cuenta solo de Google (sin contraseña ni Apple), con la marca
    When: Desvincula Google
    Then: Rechazado: es su única forma de entrar; Google sigue
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    await _con(uow, user, _google(user))

    with pytest.raises(ValueError, match="only authentication method"):
        await _desvincula(uow).execute(
            UnlinkGoogleAccountRequestDTO(user_id=str(user.id)), reautenticado=True
        )

    assert await _proveedores(uow, user) == {OAuthProvider.GOOGLE}
