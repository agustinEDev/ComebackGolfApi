"""
Entrar con Apple (ADR-060): el código del ticket o de la hoja nativa, con su cliente y su
nonce; las reglas de Google (vínculo, correo verificado, alta); el nombre solo para el
alta, y `name_missing` cuando la cuenta no lo tiene.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.dto.apple_dto import (
    AppleNativeLoginRequestDTO,
    AppleTicketLoginRequestDTO,
)
from src.modules.user.application.dto.device_dto import RegisterDeviceResponseDTO
from src.modules.user.application.ports.apple_sign_in_service_interface import ClienteDeApple
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.use_cases.apple_login_use_case import (
    AppleAccountLinkedToAnotherAppleError,
    AppleAuthFailedError,
    AppleEmailMissingError,
    AppleEmailNotVerifiedError,
    AppleLoginUseCase,
)
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.errors.user_errors import IdentidadYaVinculadaError
from src.modules.user.domain.exceptions import AccountDeactivatedException
from src.modules.user.domain.value_objects.email import Email
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.security.security_audit_logger import SecurityAuditLogger
from src.shared.infrastructure.security.jwt_handler import JWTTokenService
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


def _caso(
    uow: InMemoryUnitOfWork, apple: AppleFalso, propia: InMemoryUnitOfWork | None = None
) -> AppleLoginUseCase:
    dispositivo = AsyncMock()
    dispositivo.execute.return_value = RegisterDeviceResponseDTO(
        device_id="550e8400-e29b-41d4-a716-446655440099",
        is_new_device=True,
        message="New device registered",
    )
    return AppleLoginUseCase(
        uow,
        JWTTokenService(),
        apple,
        sello(),
        dispositivo,
        AsyncMock(),
        security_audit=SecurityAuditLogger(),
        email_service=AsyncMock(),
        cifrado=cifrado(),
        # La revocación, con su propia unidad de trabajo (otra sesión)
        revocaciones=IntentaLasRevocaciones(propia or uow, apple, cifrado()),
    )


def _con_ticket(*, from_app=False, first_name=None, last_name=None) -> AppleTicketLoginRequestDTO:
    ticket = sello().sella("code-1", from_app=from_app, first_name=first_name, last_name=last_name)
    return AppleTicketLoginRequestDTO(ticket=ticket, nonce=NONCE)


async def _vinculo(uow, user_id):
    async with uow:
        return await uow.oauth_accounts.find_by_user_id_and_provider(user_id, OAuthProvider.APPLE)


async def test_login_with_ticket_exchanges_its_code_as_web_with_the_nonce():
    """
    Given: Un ticket sellado por la vuelta de la web
    When: Se entra con él y su nonce
    Then: Se canjea su código como cliente WEB, sin from_app, con ese nonce
    """
    apple = AppleFalso()
    await _caso(InMemoryUnitOfWork(), apple).execute(_con_ticket())

    assert [(c.code, c.cliente, c.raw_nonce, c.from_app) for c in apple.canjes] == [
        ("code-1", ClienteDeApple.WEB, NONCE, False)
    ]


async def test_login_with_app_ticket_exchanges_with_from_app():
    """
    Given: Un ticket sellado por la vuelta de la app de Android
    When: Se entra con él
    Then: El canje lleva from_app (Apple exige la misma vuelta)
    """
    apple = AppleFalso()
    await _caso(InMemoryUnitOfWork(), apple).execute(_con_ticket(from_app=True))

    assert apple.canjes[0].from_app is True


async def test_login_native_exchanges_as_native_client():
    """
    Given: El código de la hoja nativa de iOS
    When: Se entra con él
    Then: Se canjea como cliente NATIVO, sin from_app, con su nonce
    """
    apple = AppleFalso()
    await _caso(InMemoryUnitOfWork(), apple).execute(
        AppleNativeLoginRequestDTO(authorization_code="native-1", nonce=NONCE)
    )

    assert [(c.code, c.cliente, c.raw_nonce, c.from_app) for c in apple.canjes] == [
        ("native-1", ClienteDeApple.NATIVO, NONCE, False)
    ]


async def test_login_with_tampered_ticket_fails_without_exchanging():
    """
    Given: Un ticket manipulado
    When: Se entra con él
    Then: AppleAuthFailedError, y Apple ni se llama
    """
    apple = AppleFalso()
    with pytest.raises(AppleAuthFailedError):
        await _caso(InMemoryUnitOfWork(), apple).execute(
            AppleTicketLoginRequestDTO(ticket=_con_ticket().ticket[:-4] + "AAAA", nonce=NONCE)
        )
    assert apple.canjes == []


async def test_login_when_apple_rejects_the_code_fails():
    """
    Given: Apple no canjea el código (o el id_token no vale)
    When: Se entra
    Then: AppleAuthFailedError
    """
    with pytest.raises(AppleAuthFailedError):
        await _caso(InMemoryUnitOfWork(), AppleFalso(falla_el_canje=True)).execute(_con_ticket())


async def test_login_new_account_with_name_creates_it_with_that_name():
    """
    Given: Nadie con ese correo y el nombre en el ticket (primera vez)
    When: Se entra
    Then: Cuenta nueva con ese nombre, verificada, sin name_missing; el vínculo guarda
          el refresh token cifrado, su client id y si el correo es de reenvío
    """
    uow = InMemoryUnitOfWork()
    respuesta = await _caso(uow, AppleFalso(is_private_email=True)).execute(
        _con_ticket(first_name="María", last_name="O'Connor")
    )

    assert respuesta.is_new_user is True
    assert respuesta.name_missing is False
    assert (respuesta.user.first_name, respuesta.user.last_name) == ("María", "O'Connor")
    async with uow:
        user = await uow.users.find_by_email(Email("ana@example.com"))
    vinculo = await _vinculo(uow, user.id)
    assert vinculo.client_id == SERVICES_ID
    assert vinculo.is_private_email is True
    assert (
        cifrado().descifra(vinculo.refresh_token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
        == "apple-refresh-1"
    )


async def test_login_native_new_account_takes_the_name_from_the_body():
    """
    Given: Alta desde la hoja nativa con nombre y apellidos
    When: Se entra
    Then: La cuenta los lleva y el vínculo, el client id del bundle
    """
    uow = InMemoryUnitOfWork()
    respuesta = await _caso(uow, AppleFalso()).execute(
        AppleNativeLoginRequestDTO(
            authorization_code="n-1", nonce=NONCE, given_name="Ana", family_name="Lopez"
        )
    )

    assert (respuesta.user.first_name, respuesta.user.last_name) == ("Ana", "Lopez")
    async with uow:
        user = await uow.users.find_by_email(Email("ana@example.com"))
    assert (await _vinculo(uow, user.id)).client_id == BUNDLE_ID


@pytest.mark.parametrize(
    ("first_name", "last_name"),
    [
        (None, None),
        ("Ana", None),
        ("Ana1", "Lopez"),  # no es un nombre
        ("A" * 51, "Lopez"),  # no cabe en la base de datos
        ("<b>", "Lopez"),
    ],
)
async def test_login_new_account_without_a_valid_name_flags_name_missing(first_name, last_name):
    """
    Given: Alta sin nombre, o con uno que no vale
    When: Se entra
    Then: name_missing; lo que no valía no se guarda (ni se inventa, ni el correo)
    """
    respuesta = await _caso(InMemoryUnitOfWork(), AppleFalso()).execute(
        _con_ticket(first_name=first_name, last_name=last_name)
    )

    assert respuesta.name_missing is True
    assert "@" not in respuesta.user.first_name + respuesta.user.last_name
    assert respuesta.user.first_name in ("", "Ana")
    assert respuesta.user.last_name in ("", "Lopez")


async def test_login_existing_link_ignores_the_ticket_name_and_works_without_email():
    """
    Given: Una cuenta ya vinculada a ese Apple, y Apple sin correo esta vez
    When: Se entra con un nombre distinto en el ticket
    Then: Entra con su cuenta, sin cambiarle el nombre
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    async with uow:
        await uow.users.save(user)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(user.id, OAuthProvider.APPLE, "apple-sub-1", "ana@example.com")
        )

    respuesta = await _caso(uow, AppleFalso(email=None)).execute(
        _con_ticket(first_name="Otro", last_name="Nombre")
    )

    assert respuesta.is_new_user is False
    assert (respuesta.user.first_name, respuesta.user.last_name) == ("Ana", "Lopez")
    assert respuesta.name_missing is False


async def test_login_without_link_and_without_email_raises_email_missing():
    """
    Given: Apple sin correo y sin vínculo
    When: Se entra
    Then: AppleEmailMissingError
    """
    with pytest.raises(AppleEmailMissingError):
        await _caso(InMemoryUnitOfWork(), AppleFalso(email=None)).execute(_con_ticket())


async def test_login_without_link_and_unverified_email_raises_not_verified():
    """
    Given: Apple con el correo sin verificar, sin vínculo
    When: Se entra
    Then: AppleEmailNotVerifiedError
    """
    with pytest.raises(AppleEmailNotVerifiedError):
        await _caso(InMemoryUnitOfWork(), AppleFalso(email_verified=False)).execute(_con_ticket())


async def test_login_verified_account_with_another_apple_is_rejected():
    """
    Given: Una cuenta verificada con ese correo y otro Apple vinculado
    When: Se entra con un Apple distinto y el mismo correo
    Then: AppleAccountLinkedToAnotherAppleError
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    async with uow:
        await uow.users.save(user)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(user.id, OAuthProvider.APPLE, "otro-sub", "ana@example.com")
        )

    with pytest.raises(AppleAccountLinkedToAnotherAppleError):
        await _caso(uow, AppleFalso()).execute(_con_ticket())


async def test_login_deactivated_account_is_rejected():
    """
    Given: La cuenta vinculada, desactivada
    When: Se entra
    Then: AccountDeactivatedException
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    user.deactivate()
    async with uow:
        await uow.users.save(user)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(user.id, OAuthProvider.APPLE, "apple-sub-1", "ana@example.com")
        )

    with pytest.raises(AccountDeactivatedException):
        await _caso(uow, AppleFalso()).execute(_con_ticket())


async def _rechazo(uow, apple, request=None):
    """Entra esperando un rechazo; devuelve la cola de la revocación (la misma base de
    datos: la unidad de trabajo propia va sobre el mismo almacén)."""
    propia = uow
    with pytest.raises(Exception) as rechazo:
        await _caso(uow, apple, propia).execute(request or _con_ticket())
    async with propia:
        cola = propia.apple_revocations.todas()
    return rechazo.value, cola


@pytest.mark.parametrize(
    ("apple", "esperado"),
    [
        (AppleFalso(email=None), AppleEmailMissingError),
        (AppleFalso(email_verified=False), AppleEmailNotVerifiedError),
    ],
)
async def test_login_rejected_after_exchange_revokes_the_fresh_token(apple, esperado):
    """
    Given: Un acceso que Apple canjea pero se rechaza (sin correo, o sin verificar)
    When: Se entra
    Then: El mismo rechazo, y el token recién dado se revoca y no queda en la cola
    """
    error, cola = await _rechazo(InMemoryUnitOfWork(), apple)

    assert isinstance(error, esperado)
    assert apple.revocados == [("apple-refresh-1", SERVICES_ID)]
    assert cola == []


async def test_login_with_another_apple_revokes_the_fresh_token():
    """
    Given: La cuenta de ese correo ya tiene otro Apple
    When: Se entra
    Then: AppleAccountLinkedToAnotherAppleError, y el token nuevo se revoca
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    user = cuenta()
    async with uow:
        await uow.users.save(user)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(user.id, OAuthProvider.APPLE, "otro-sub", "ana@example.com")
        )

    error, _ = await _rechazo(uow, apple)

    assert isinstance(error, AppleAccountLinkedToAnotherAppleError)
    assert apple.revocados == [("apple-refresh-1", SERVICES_ID)]


@pytest.mark.parametrize(
    ("guardado", "queda"),
    [
        (None, "nuevo"),  # sin token de ese cliente: se guarda, para revocarlo al borrar
        ("viejo", "viejo"),  # ya tiene uno de ese cliente: no se toca
    ],
    ids=["cliente sin token", "cliente con token"],
)
async def test_login_deactivated_stores_only_a_missing_client_token_and_revokes_nothing(
    guardado, queda
):
    """
    Given: La cuenta vinculada a ese Apple, desactivada, con o sin token de la web
    When: Entra desde la web
    Then: AccountDeactivatedException; nada se revoca (ese Apple está vinculado, L1); el
          token nuevo se guarda solo si no había ninguno de ese cliente (L2)
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    user = cuenta()
    user.deactivate()
    cifrado_ = cifrado()
    async with uow:
        await uow.users.save(user)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(
                user.id,
                OAuthProvider.APPLE,
                "apple-sub-1",
                "ana@example.com",
                refresh_token_cifrado=(
                    cifrado_.cifra(guardado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
                    if guardado
                    else None
                ),
                client_id=SERVICES_ID if guardado else None,
            )
        )

    error, cola = await _rechazo(uow, apple)

    assert isinstance(error, AccountDeactivatedException)
    assert apple.revocados == [] and cola == []
    async with uow:
        vinculo = await uow.oauth_accounts.find_by_user_id_and_provider(
            user.id, OAuthProvider.APPLE
        )
    texto = cifrado_.descifra(
        vinculo.refresh_token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE
    )
    assert texto == ("apple-refresh-1" if queda == "nuevo" else "viejo")


async def test_login_rejected_when_apple_cannot_revoke_keeps_it_queued_and_same_error():
    """
    Given: Un acceso rechazado tras el canje y Apple que no revoca
    When: Se entra
    Then: El mismo rechazo; el token queda en la cola propia, cifrado, con un fallo
    """
    apple = AppleFalso(email_verified=False, falla_la_revocacion=True)

    error, cola = await _rechazo(InMemoryUnitOfWork(), apple)

    assert isinstance(error, AppleEmailNotVerifiedError)
    assert [(r.client_id, r.attempts) for r in cola] == [(SERVICES_ID, 1)]
    assert "apple-refresh-1" not in cola[0].token_cifrado


async def test_login_rejected_when_the_queue_fails_still_raises_the_same_error():
    """
    Given: Un acceso rechazado y la unidad de trabajo de la revocación rota
    When: Se entra
    Then: El mismo rechazo (la revocación nunca lo cambia)
    """
    apple = AppleFalso(email_verified=False)
    rota = MagicMock()
    rota.__aenter__ = AsyncMock(side_effect=RuntimeError("db down"))
    caso = _caso(InMemoryUnitOfWork(), apple)
    caso._revocaciones = IntentaLasRevocaciones(rota, apple, cifrado())

    with pytest.raises(AppleEmailNotVerifiedError):
        await caso.execute(_con_ticket())


async def test_login_ok_revokes_nothing():
    """
    Given: Un alta que sale bien
    When: Se entra
    Then: Nada se revoca
    """
    apple = AppleFalso()
    await _caso(InMemoryUnitOfWork(), apple).execute(_con_ticket())

    assert apple.revocados == []


async def test_login_auto_link_race_maps_to_auth_failed_and_revokes():
    """
    Given: Una cuenta con ese correo y otra petición que vincula su Apple a la vez (la
          restricción salta al guardar)
    When: Se entra
    Then: AppleAuthFailedError, y el token nuevo se revoca
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    await _con_cuenta(uow)
    uow.oauth_accounts.save = AsyncMock(side_effect=IdentidadYaVinculadaError("race"))

    error, _ = await _rechazo(uow, apple)

    assert isinstance(error, AppleAuthFailedError)
    assert apple.revocados == [("apple-refresh-1", SERVICES_ID)]


async def _con_cuenta(uow):
    user = cuenta()
    async with uow:
        await uow.users.save(user)
    return user


async def test_login_native_passes_the_identity_token_to_the_exchange():
    """
    Given: La hoja nativa con su identityToken
    When: Se entra
    Then: El canje lo recibe (por si el id_token del canje no trae el nonce)
    """
    apple = AppleFalso()
    await _caso(InMemoryUnitOfWork(), apple).execute(
        AppleNativeLoginRequestDTO(authorization_code="n-1", nonce=NONCE, identity_token="hoja.jwt")
    )

    assert apple.canjes[0].identity_token == "hoja.jwt"
