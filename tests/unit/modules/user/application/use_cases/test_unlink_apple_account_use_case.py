"""
Desvincular Apple (ADR-060): la marca antes que nada, otra forma de entrar, y la
revocación encolada en la misma transacción e intentada al momento tras confirmarla:
revocada, sale de la cola; si Apple falla, se queda (con el fallo apuntado).
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.dto.apple_dto import UnlinkAppleAccountRequestDTO
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.use_cases.unlink_apple_account_use_case import (
    AppleNotLinkedError,
    AppleOnlySignInMethodError,
    ReauthenticationRequiredError,
    UnlinkAppleAccountUseCase,
)
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.apple_de_prueba import SERVICES_ID, AppleFalso, cifrado, cuenta

pytestmark = pytest.mark.asyncio


def _caso(uow, apple, *, audit=None, email=None, propia=None) -> UnlinkAppleAccountUseCase:
    # La propia de la revocación, por defecto sobre el mismo almacén: la misma base de datos
    return UnlinkAppleAccountUseCase(
        uow,
        IntentaLasRevocaciones(propia or uow, apple, cifrado()),
        email_service=email or AsyncMock(),
        security_audit=audit or MagicMock(),
    )


def _apple(user, *, con_token=True) -> UserOAuthAccount:
    return UserOAuthAccount.create(
        user.id,
        OAuthProvider.APPLE,
        "apple-sub-1",
        "ana@example.com",
        refresh_token_cifrado=(
            cifrado().cifra("rt-1", contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE) if con_token else None
        ),
        client_id=SERVICES_ID if con_token else None,
        is_private_email=False,
    )


async def _con(uow, user, *vinculos):
    async with uow:
        await uow.users.save(user)
        for vinculo in vinculos:
            await uow.oauth_accounts.save(vinculo)
    return user


async def _estado(uow, user):
    async with uow:
        apple = await uow.oauth_accounts.find_by_user_id_and_provider(user.id, OAuthProvider.APPLE)
        cola = uow.apple_revocations.todas()
    return apple, cola


def _peticion(user) -> UnlinkAppleAccountRequestDTO:
    return UnlinkAppleAccountRequestDTO(user_id=str(user.id))


async def test_unlink_with_mark_removes_link_and_revokes_now():
    """
    Given: Una cuenta con contraseña y Apple (con token), y la marca
    When: Desvincula Apple
    Then: Sin vínculo; Apple revoca ese token con su client id; la cola queda vacía; al log
    """
    uow, apple, audit = InMemoryUnitOfWork(), AppleFalso(), MagicMock()
    user = cuenta()
    await _con(uow, user, _apple(user))

    respuesta = await _caso(uow, apple, audit=audit).execute(_peticion(user), reautenticado=True)

    assert respuesta.provider == "apple"
    assert apple.revocados == [("rt-1", SERVICES_ID)]
    assert await _estado(uow, user) == (None, [])
    assert audit.log_oauth_account_unlinked.call_args.kwargs["provider"] == OAuthProvider.APPLE


async def test_unlink_when_apple_fails_keeps_the_revocation_queued():
    """
    Given: Apple no responde al revocar
    When: Desvincula Apple
    Then: Desvinculado igual; la revocación sigue en la cola con un intento fallido
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))

    await _caso(uow, AppleFalso(falla_la_revocacion=True)).execute(
        _peticion(user), reautenticado=True
    )

    vinculo, cola = await _estado(uow, user)
    assert vinculo is None
    assert [(r.client_id, r.attempts) for r in cola] == [(SERVICES_ID, 1)]


async def test_unlink_without_mark_is_refused_and_keeps_everything():
    """
    Given: Una cuenta con Apple, sin la marca
    When: Desvincula Apple
    Then: ReauthenticationRequiredError; el vínculo sigue y nada se revoca
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    user = cuenta()
    await _con(uow, user, _apple(user))

    with pytest.raises(ReauthenticationRequiredError):
        await _caso(uow, apple).execute(_peticion(user), reautenticado=False)

    vinculo, cola = await _estado(uow, user)
    assert vinculo is not None and cola == [] and apple.revocados == []


async def test_unlink_without_mark_is_refused_even_without_apple():
    """
    Given: Una cuenta sin Apple, sin la marca
    When: Desvincula Apple
    Then: ReauthenticationRequiredError, no AppleNotLinked: el 403 no dice si lo tiene
    """
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta())

    with pytest.raises(ReauthenticationRequiredError):
        await _caso(uow, AppleFalso()).execute(_peticion(user), reautenticado=False)


async def test_unlink_without_apple_raises_not_linked():
    """
    Given: Una cuenta sin Apple, con la marca
    When: Desvincula Apple
    Then: AppleNotLinkedError
    """
    uow = InMemoryUnitOfWork()
    user = await _con(uow, cuenta())

    with pytest.raises(AppleNotLinkedError):
        await _caso(uow, AppleFalso()).execute(_peticion(user), reautenticado=True)


async def test_unlink_apple_only_account_is_refused():
    """
    Given: Una cuenta solo de Apple (sin contraseña ni otro proveedor), con la marca del
          código del correo (ADR-061)
    When: Desvincula Apple
    Then: AppleOnlySignInMethodError; el vínculo sigue y nada se encola
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    await _con(uow, user, _apple(user))

    with pytest.raises(AppleOnlySignInMethodError):
        await _caso(uow, AppleFalso()).execute(_peticion(user), reautenticado=True)

    vinculo, cola = await _estado(uow, user)
    assert vinculo is not None and cola == []


async def test_unlink_without_password_and_without_mark_is_refused():
    """
    Given: Una cuenta sin contraseña, con Apple y Google, sin la marca
    When: Desvincula Apple
    Then: ReauthenticationRequiredError: sin contraseña también pide la marca, la del código
          del correo (ADR-061); el vínculo sigue y nada se encola
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    google = UserOAuthAccount.create(user.id, OAuthProvider.GOOGLE, "g-1", "ana@example.com")
    await _con(uow, user, _apple(user), google)

    with pytest.raises(ReauthenticationRequiredError):
        await _caso(uow, AppleFalso()).execute(_peticion(user), reautenticado=False)

    vinculo, cola = await _estado(uow, user)
    assert vinculo is not None and cola == []


async def test_unlink_without_password_but_with_google_and_the_code_mark_is_allowed():
    """
    Given: Una cuenta sin contraseña, con Apple y Google, y la marca del código del correo
    When: Desvincula Apple
    Then: Se desvincula: Google sigue siendo una forma de entrar
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    google = UserOAuthAccount.create(user.id, OAuthProvider.GOOGLE, "g-1", "ana@example.com")
    await _con(uow, user, _apple(user), google)

    await _caso(uow, AppleFalso()).execute(_peticion(user), reautenticado=True)

    vinculo, _ = await _estado(uow, user)
    assert vinculo is None


async def test_unlink_link_without_token_enqueues_nothing():
    """
    Given: Un Apple vinculado sin token guardado
    When: Desvincula Apple
    Then: Se desvincula; ni cola ni llamada a Apple
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    user = cuenta()
    await _con(uow, user, _apple(user, con_token=False))

    await _caso(uow, apple).execute(_peticion(user), reautenticado=True)

    assert await _estado(uow, user) == (None, [])
    assert apple.revocados == []


def _rota() -> MagicMock:
    """Una unidad de trabajo cuya base de datos falla al entrar."""
    rota = MagicMock()
    rota.__aenter__ = AsyncMock(side_effect=RuntimeError("db down"))
    rota.__aexit__ = AsyncMock(return_value=False)
    return rota


async def test_unlink_when_revocation_db_fails_still_succeeds_and_notifies():
    """
    Given: La base de datos de la revocación falla, y Apple no revoca
    When: Desvincula Apple
    Then: Responde bien, el vínculo no está, y el aviso por correo sale igual
    """
    uow, email = InMemoryUnitOfWork(), AsyncMock()
    user = cuenta()
    await _con(uow, user, _apple(user))

    respuesta = await _caso(
        uow, AppleFalso(falla_la_revocacion=True), email=email, propia=_rota()
    ).execute(_peticion(user), reautenticado=True)

    assert respuesta.provider == "apple"
    vinculo, cola = await _estado(uow, user)
    assert vinculo is None and len(cola) == 1
    email.send_apple_account_notice.assert_awaited_once()


async def test_unlink_revokes_after_the_notice():
    """
    Given: Una cuenta con Apple
    When: Desvincula Apple
    Then: El aviso sale ANTES de intentar la revocación (es lo último)
    """
    uow, email, orden = InMemoryUnitOfWork(), AsyncMock(), []
    user = cuenta()
    await _con(uow, user, _apple(user))
    email.send_apple_account_notice.side_effect = lambda **_: orden.append("aviso") or True
    apple = AppleFalso()
    revoca = apple.revoca

    async def _revoca(token, client_id):
        orden.append("revoca")
        await revoca(token, client_id)

    apple.revoca = _revoca

    await _caso(uow, apple, email=email).execute(_peticion(user), reautenticado=True)

    assert orden == ["aviso", "revoca"]
