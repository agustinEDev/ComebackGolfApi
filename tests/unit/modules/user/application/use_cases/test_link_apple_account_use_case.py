"""
Vincular Apple (ADR-060), con las reglas de vincular Google: el correo de la cuenta
verificado y la marca de contraseña antes de abrir el ticket o gastar el código; un Apple
por cuenta y en una sola cuenta; el token guardado cifrado.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.dto.apple_dto import (
    AppleNativeRequestDTO,
    AppleTicketRequestDTO,
)
from src.modules.user.application.ports.apple_sign_in_service_interface import ClienteDeApple
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.use_cases.link_apple_account_use_case import (
    AppleAlreadyLinkedError,
    AppleAlreadyLinkedToAnotherAccountError,
    AppleEmailMissingError,
    AppleLinkNeedsVerifiedEmailError,
    LinkAppleAccountUseCase,
    ReauthenticationRequiredError,
)
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.apple_de_prueba import (
    BUNDLE_ID,
    NONCE,
    SERVICES_ID,
    AppleFalso,
    cifrado,
    cuenta,
    sello,
)

pytestmark = pytest.mark.asyncio


def _caso(uow, apple, *, audit=None, email=None) -> LinkAppleAccountUseCase:
    return LinkAppleAccountUseCase(
        uow,
        apple,
        sello(),
        cifrado(),
        security_audit=audit or MagicMock(),
        email_service=email or AsyncMock(),
    )


def _ticket() -> AppleTicketRequestDTO:
    return AppleTicketRequestDTO(ticket=sello().sella("code-1", from_app=False), nonce=NONCE)


async def _con(uow, user, *vinculos):
    async with uow:
        await uow.users.save(user)
        for vinculo in vinculos:
            await uow.oauth_accounts.save(vinculo)
    return user


async def _apple_de(uow, user):
    async with uow:
        return await uow.oauth_accounts.find_by_user_id_and_provider(user.id, OAuthProvider.APPLE)


async def test_link_with_mark_saves_link_with_encrypted_token():
    """
    Given: Una cuenta verificada con contraseña y la marca
    When: Vincula Apple con el ticket
    Then: El vínculo guarda el sub, el correo, el token cifrado y el client id web; al log
    """
    uow, apple, audit = InMemoryUnitOfWork(), AppleFalso(), MagicMock()
    user = await _con(uow, cuenta())

    respuesta = await _caso(uow, apple, audit=audit).execute(
        _ticket(), str(user.id), reautenticado=True
    )

    assert respuesta.provider == "apple"
    vinculo = await _apple_de(uow, user)
    assert vinculo.provider_user_id == "apple-sub-1"
    assert vinculo.client_id == SERVICES_ID
    assert (
        cifrado().descifra(vinculo.refresh_token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
        == "apple-refresh-1"
    )
    assert audit.log_oauth_account_linked.call_args.kwargs["provider"] == OAuthProvider.APPLE


async def test_link_native_exchanges_as_native_with_bundle_client():
    """
    Given: Una cuenta verificada y la marca, desde la hoja nativa
    When: Vincula Apple
    Then: Canje NATIVO con su nonce; el vínculo lleva el bundle id
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    user = await _con(uow, cuenta())

    await _caso(uow, apple).execute(
        AppleNativeRequestDTO(authorization_code="n-1", nonce=NONCE),
        str(user.id),
        reautenticado=True,
    )

    assert (apple.canjes[0].cliente, apple.canjes[0].raw_nonce) == (ClienteDeApple.NATIVO, NONCE)
    assert (await _apple_de(uow, user)).client_id == BUNDLE_ID


async def test_link_without_mark_and_with_password_is_refused_before_exchanging():
    """
    Given: Una cuenta con contraseña, sin la marca
    When: Vincula Apple
    Then: ReauthenticationRequiredError y Apple ni se llama
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    user = await _con(uow, cuenta())

    with pytest.raises(ReauthenticationRequiredError):
        await _caso(uow, apple).execute(_ticket(), str(user.id), reautenticado=False)
    assert apple.canjes == []


async def test_link_without_password_needs_no_mark():
    """
    Given: Una cuenta solo de Google (sin contraseña), verificada
    When: Vincula Apple sin marca
    Then: Se vincula (no tiene contraseña que confirmar, como con Google)
    """
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta(con_contrasena=False))

    await _caso(uow, AppleFalso()).execute(_ticket(), str(user.id), reautenticado=False)

    assert await _apple_de(uow, user) is not None


async def test_link_with_unverified_account_email_is_refused_before_exchanging():
    """
    Given: Una cuenta con el correo sin verificar
    When: Vincula Apple, con la marca
    Then: AppleLinkNeedsVerifiedEmailError y Apple ni se llama
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    user = await _con(uow, cuenta(verificada=False))

    with pytest.raises(AppleLinkNeedsVerifiedEmailError):
        await _caso(uow, apple).execute(_ticket(), str(user.id), reautenticado=True)
    assert apple.canjes == []


async def test_link_apple_of_another_account_is_refused():
    """
    Given: Ese Apple ya vinculado a otra cuenta
    When: Vincula Apple
    Then: AppleAlreadyLinkedToAnotherAccountError, y no se vincula
    """
    uow = InMemoryUnitOfWork()
    otra = await _con(uow, cuenta("otra@example.com"))
    await _con(
        uow,
        otra,
        UserOAuthAccount.create(otra.id, OAuthProvider.APPLE, "apple-sub-1", "x@example.com"),
    )
    user = await _con(uow, cuenta())

    with pytest.raises(AppleAlreadyLinkedToAnotherAccountError):
        await _caso(uow, AppleFalso()).execute(_ticket(), str(user.id), reautenticado=True)
    assert await _apple_de(uow, user) is None


@pytest.mark.parametrize("sub_guardado", ["apple-sub-1", "otro-sub"])
async def test_link_when_account_already_has_apple_is_refused(sub_guardado):
    """
    Given: La cuenta ya tiene un Apple (este u otro)
    When: Vincula Apple
    Then: AppleAlreadyLinkedError
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(
        uow,
        user,
        UserOAuthAccount.create(user.id, OAuthProvider.APPLE, sub_guardado, "ana@example.com"),
    )

    with pytest.raises(AppleAlreadyLinkedError):
        await _caso(uow, AppleFalso()).execute(_ticket(), str(user.id), reautenticado=True)


async def test_link_without_apple_email_is_refused():
    """
    Given: Apple no da correo
    When: Vincula Apple
    Then: AppleEmailMissingError (el vínculo necesita uno)
    """
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta())

    with pytest.raises(AppleEmailMissingError):
        await _caso(uow, AppleFalso(email=None)).execute(
            _ticket(), str(user.id), reautenticado=True
        )
