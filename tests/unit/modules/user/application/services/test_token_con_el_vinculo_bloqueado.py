"""
Dos accesos con Apple a la vez sobre el mismo vínculo (CodeRabbit en #123): sin bloqueo,
cada uno lee el vínculo antes de que el otro confirme y el segundo pisa el token del
primero. Ahora, antes de leer los tokens del vínculo, se bloquea la cuenta y luego el
vínculo (el orden de ADR-059: la cuenta antes que lo que borra la anonimización), y se
lee la fila actual.

  Paso al guardar el token               | Resultado
  ---------------------------------------|---------------------------------------------
  login con el vínculo ya hecho          | bloquea la cuenta, luego el vínculo, y actualiza
                                         |   el vínculo recién leído (no el de antes)
  sin token (Google)                     | no bloquea nada nuevo
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.services.resuelve_la_cuenta_externa import (
    ResuelveLaCuentaExterna,
)
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.apple_de_prueba import BUNDLE_ID, SERVICES_ID, cifrado, cuenta

pytestmark = pytest.mark.asyncio


def _identidad(client_id: str, token: str | None) -> IdentidadExterna:
    return IdentidadExterna(
        provider=OAuthProvider.APPLE,
        subject="apple-sub-1",
        email="ana@example.com",
        email_verified=True,
        first_name="",
        last_name="",
        is_private_email=False,
        refresh_token=token,
        client_id=client_id if token else None,
    )


async def _escena():
    uow = InMemoryUnitOfWork()
    user = cuenta()
    vinculo = UserOAuthAccount.create(
        user.id, OAuthProvider.APPLE, "apple-sub-1", "ana@example.com"
    )
    async with uow:
        await uow.users.save(user)
        await uow.oauth_accounts.save(vinculo)
    return uow, user, vinculo


def _resolutor(uow) -> ResuelveLaCuentaExterna:
    return ResuelveLaCuentaExterna(
        uow, security_audit=MagicMock(), email_service=AsyncMock(), cifrado=cifrado()
    )


async def test_login_locks_the_account_then_the_link_before_writing_the_token():
    """
    Given: Una cuenta con su Apple vinculado
    When: Entra con Apple y trae token
    Then: Bloquea la cuenta y DESPUÉS el vínculo, y guarda sobre el vínculo recién leído
    """
    uow, _, vinculo = await _escena()
    orden: list[str] = []
    cuenta_original = uow.users.find_by_id_for_update
    vinculo_original = uow.oauth_accounts.find_by_id_for_update

    async def _cuenta(uid):
        orden.append("cuenta")
        return await cuenta_original(uid)

    async def _vinculo(vid):
        orden.append("vinculo")
        return await vinculo_original(vid)

    uow.users.find_by_id_for_update = _cuenta
    uow.oauth_accounts.find_by_id_for_update = _vinculo

    await _resolutor(uow).resuelve(
        _identidad(SERVICES_ID, "rt-web"), ip_address="1.2.3.4", user_agent="UA"
    )

    assert orden == ["cuenta", "vinculo"]
    assert vinculo.client_id == SERVICES_ID


async def test_login_writes_on_the_freshly_read_link_keeping_the_other_client_token():
    """
    Given: El vínculo leído al principio sin tokens, y otro acceso (app de iOS) que guarda
           el suyo antes de que este escriba
    When: Este (web) guarda su token
    Then: Quedan los dos: el de la web y el de iOS (no se pisa con lo leído antes)
    """
    uow, _, vinculo = await _escena()
    viejo = UserOAuthAccount(
        id=vinculo.id,
        user_id=vinculo.user_id,
        provider=vinculo.provider,
        provider_user_id=vinculo.provider_user_id,
        provider_email=vinculo.provider_email,
        created_at=vinculo.created_at,
    )
    vinculo.actualiza_el_token("k.nativo", BUNDLE_ID)

    # Lo leído al principio es la copia vieja (sin el token de iOS)
    uow.oauth_accounts.find_by_provider_and_provider_user_id = AsyncMock(return_value=viejo)

    await _resolutor(uow).resuelve(
        _identidad(SERVICES_ID, "rt-web"), ip_address="1.2.3.4", user_agent="UA"
    )

    assert [cliente for _, cliente in vinculo.tokens_guardados()] == [SERVICES_ID, BUNDLE_ID]


async def test_login_without_token_locks_nothing_more():
    """
    Given: Un acceso sin token (como Google)
    When: Se resuelve la cuenta
    Then: Ni la cuenta ni el vínculo se bloquean para guardar nada
    """
    uow, _, _ = await _escena()
    uow.oauth_accounts.find_by_id_for_update = AsyncMock()

    await _resolutor(uow).resuelve(_identidad(SERVICES_ID, None), ip_address="1", user_agent="U")

    uow.oauth_accounts.find_by_id_for_update.assert_not_called()
