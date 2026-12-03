"""
Resolver la cuenta de una identidad con refresh token (Apple) o sin correo (ADR-060):

  #  Situación                                          | Resultado
  ---|----------------------------------------------------|---------------------------
  T1 alta con refresh token                             | vínculo con el token CIFRADO,
                                                         | su client id y si es de reenvío
  T2 vínculo automático con refresh token               | igual
  T3 login con vínculo y token nuevo                    | el vínculo guarda el nuevo
  T4 refresh token sin cifrado configurado              | falla cerrado, nada escrito
  T5 sin refresh token (Google) y sin cifrado           | como siempre; nada de Apple
  E1 sin correo, con vínculo                            | login
  E2 sin correo, sin vínculo                            | CorreoExternoAusenteError, nada escrito
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.services.resuelve_la_cuenta_externa import (
    CorreoExternoAusenteError,
    ResuelveLaCuentaExterna,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.email import Email
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.security.cifrado_de_secretos import CifradoDeSecretos

pytestmark = pytest.mark.asyncio

CORREO = "abc@privaterelay.appleid.com"
SUB = "001234.apple.sub"
REFRESH = "r.refresh-de-apple"
SERVICES_ID = "com.comebackgolf.signin"
BUNDLE_ID = "com.comebackgolf.app"


def _apple(
    *, email: str | None = CORREO, refresh: str | None = REFRESH, client_id=SERVICES_ID
) -> IdentidadExterna:
    return IdentidadExterna(
        provider=OAuthProvider.APPLE,
        subject=SUB,
        email=email,
        email_verified=email is not None,
        first_name="Ana",
        last_name="Ruiz",
        is_private_email=True,
        refresh_token=refresh,
        client_id=client_id,
    )


@pytest.fixture
def uow():
    return InMemoryUnitOfWork()


@pytest.fixture
def cifrado():
    return CifradoDeSecretos([bytes(range(32))])


def _resolutor(uow, cifrado=None):
    return ResuelveLaCuentaExterna(
        uow, security_audit=MagicMock(), email_service=AsyncMock(), cifrado=cifrado
    )


async def _resuelve(resolutor, identidad):
    return await resolutor.resuelve(identidad, ip_address="203.0.113.7", user_agent="Safari")


async def _vinculo(uow, cuenta) -> UserOAuthAccount:
    async with uow:
        return await uow.oauth_accounts.find_by_user_id_and_provider(cuenta.id, OAuthProvider.APPLE)


async def _cuenta_verificada(uow, correo=CORREO) -> User:
    cuenta = User.create(
        first_name="Ana", last_name="Ruiz", email_str=correo, plain_password="SecureP@ssw0rd123!"
    )
    cuenta.confirm_email_ownership()
    async with uow:
        await uow.users.save(cuenta)
    return cuenta


async def test_t1_signup_with_refresh_token_stores_it_encrypted(uow, cifrado):
    """
    Given: Una identidad de Apple nueva con refresh token
    When: Se resuelve (alta)
    Then: El vínculo guarda el token cifrado (nunca en claro), su client id y el reenvío
    """
    cuenta = await _resuelve(_resolutor(uow, cifrado), _apple())

    vinculo = await _vinculo(uow, cuenta.user)
    assert cuenta.es_nueva
    assert REFRESH not in vinculo.refresh_token_cifrado
    assert (
        cifrado.descifra(vinculo.refresh_token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
        == REFRESH
    )
    assert vinculo.client_id == SERVICES_ID
    assert vinculo.is_private_email is True


async def test_t2_auto_link_with_refresh_token_stores_it_encrypted(uow, cifrado):
    """
    Given: Una cuenta verificada con ese correo y una identidad de Apple con token
    When: Se resuelve (vínculo automático)
    Then: El vínculo guarda el token cifrado y su client id
    """
    existente = await _cuenta_verificada(uow)

    cuenta = await _resuelve(_resolutor(uow, cifrado), _apple())

    vinculo = await _vinculo(uow, existente)
    assert cuenta.vinculada
    assert (
        cifrado.descifra(vinculo.refresh_token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
        == REFRESH
    )
    assert vinculo.client_id == SERVICES_ID


async def test_t3_login_with_new_token_replaces_stored_one(uow, cifrado):
    """
    Given: Un vínculo de Apple con un token de la web
    When: Entra desde iOS con otro token (otro client id)
    Then: El vínculo guarda el nuevo y su client id
    """
    resolutor = _resolutor(uow, cifrado)
    primera = await _resuelve(resolutor, _apple())

    await _resuelve(resolutor, _apple(refresh="r.otro", client_id=BUNDLE_ID))

    vinculo = await _vinculo(uow, primera.user)
    assert (
        cifrado.descifra(vinculo.refresh_token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
        == "r.otro"
    )
    assert vinculo.client_id == BUNDLE_ID


async def test_t4_refresh_token_without_cipher_fails_closed(uow):
    """
    Given: Un resolutor sin cifrado (Apple apagado) y una identidad con refresh token
    When: Se resuelve
    Then: Falla, sin crear cuenta ni vínculo (el token no se guarda en claro ni se pierde)
    """
    with pytest.raises(RuntimeError):
        await _resuelve(_resolutor(uow), _apple())

    async with uow:
        assert await uow.users.find_by_email(Email(CORREO)) is None


async def test_t5_google_without_token_and_without_cipher_works(uow):
    """
    Given: Un resolutor sin cifrado y una identidad de Google (sin refresh token)
    When: Se resuelve
    Then: Alta como siempre, sin token, client id ni reenvío
    """
    google = IdentidadExterna(
        provider=OAuthProvider.GOOGLE,
        subject="g-1",
        email="ana@gmail.com",
        email_verified=True,
        first_name="Ana",
        last_name="Ruiz",
    )

    cuenta = await _resuelve(_resolutor(uow), google)

    async with uow:
        vinculo = await uow.oauth_accounts.find_by_user_id_and_provider(
            cuenta.user.id, OAuthProvider.GOOGLE
        )
    assert vinculo.refresh_token_cifrado is None
    assert vinculo.client_id is None
    assert vinculo.is_private_email is None


async def test_e1_login_by_existing_link_without_email_works(uow, cifrado):
    """
    Given: Un vínculo de Apple ya hecho
    When: Vuelve a entrar y el id_token no trae correo
    Then: Entra en su cuenta (el sub basta)
    """
    resolutor = _resolutor(uow, cifrado)
    primera = await _resuelve(resolutor, _apple())

    otra = await _resuelve(resolutor, _apple(email=None))

    assert otra.user.id == primera.user.id
    assert not otra.es_nueva


async def test_e2_without_link_and_without_email_raises_missing_email(uow, cifrado):
    """
    Given: Ningún vínculo con ese sub
    When: Llega sin correo
    Then: CorreoExternoAusenteError (APPLE_EMAIL_MISSING), y nada escrito
    """
    with pytest.raises(CorreoExternoAusenteError):
        await _resuelve(_resolutor(uow, cifrado), _apple(email=None))

    async with uow:
        assert (
            await uow.oauth_accounts.find_by_provider_and_provider_user_id(OAuthProvider.APPLE, SUB)
            is None
        )


async def test_t4_refresh_token_without_client_id_fails_closed(uow, cifrado):
    """
    Given: Una identidad con refresh token pero sin client id (no se podría revocar)
    When: Se resuelve
    Then: ValueError, sin crear cuenta ni vínculo
    """
    with pytest.raises(ValueError):
        await _resuelve(_resolutor(uow, cifrado), _apple(client_id=None))

    async with uow:
        assert await uow.users.find_by_email(Email(CORREO)) is None


async def _vinculo_de_otra_pestana(uow, cifrado, *, token_previo: str | None):
    """
    Una cuenta verificada con el vínculo de Apple ya creado por otra petición a la vez:
    la primera búsqueda de este acceso no lo vio, la segunda (con la fila bloqueada) sí.
    """
    cuenta = await _cuenta_verificada(uow)
    async with uow:
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(
                cuenta.id,
                OAuthProvider.APPLE,
                SUB,
                CORREO,
                refresh_token_cifrado=(
                    cifrado.cifra(token_previo, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
                    if token_previo
                    else None
                ),
                client_id=SERVICES_ID if token_previo else None,
                is_private_email=True,
            )
        )
    repo = uow.oauth_accounts
    buscar = repo.find_by_provider_and_provider_user_id
    vistas = []

    async def busca_sin_verlo_la_primera_vez(provider, sub):
        vistas.append(sub)
        return None if len(vistas) == 1 else await buscar(provider, sub)

    repo.find_by_provider_and_provider_user_id = busca_sin_verlo_la_primera_vez
    return cuenta


async def test_t6_concurrent_link_with_new_token_stores_it(uow, cifrado):
    """
    Given: Otra petición vinculó este Apple a la misma cuenta justo antes (otra pestaña)
    When: Este acceso, con su propio refresh token, llega a la segunda búsqueda
    Then: Es un login, y el vínculo guarda el token y el client id de este acceso
    """
    cuenta = await _vinculo_de_otra_pestana(uow, cifrado, token_previo="r.de-la-otra")

    resuelta = await _resuelve(
        _resolutor(uow, cifrado), _apple(refresh="r.de-esta", client_id=BUNDLE_ID)
    )

    vinculo = await _vinculo(uow, cuenta)
    assert not resuelta.vinculada and not resuelta.es_nueva
    assert (
        cifrado.descifra(vinculo.refresh_token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
        == "r.de-esta"
    )
    assert vinculo.client_id == BUNDLE_ID


async def test_t6_concurrent_link_without_token_keeps_stored_pair(uow, cifrado):
    """
    Given: El mismo caso, pero este acceso no trae refresh token
    When: Se resuelve
    Then: El token y el client id guardados no cambian
    """
    cuenta = await _vinculo_de_otra_pestana(uow, cifrado, token_previo="r.de-la-otra")

    await _resuelve(_resolutor(uow, cifrado), _apple(refresh=None, client_id=None))

    vinculo = await _vinculo(uow, cuenta)
    assert (
        cifrado.descifra(vinculo.refresh_token_cifrado, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
        == "r.de-la-otra"
    )
    assert vinculo.client_id == SERVICES_ID
