"""
Borrar una cuenta con Apple (ADR-060): el token se encola en la transacción del borrado y,
ya confirmado, se intenta revocar al momento (decisión del diseño: revocar tras el
commit). Revocado, sale de la cola; si Apple falla, el borrado vale igual y queda en ella.
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.use_cases.admin_delete_user_use_case import (
    AdminDeleteUserUseCase,
)
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.apple_de_prueba import SERVICES_ID, AppleFalso, cifrado, cuenta

pytestmark = pytest.mark.asyncio


class _NadaLaRetiene:
    async def lo_que_la_retiene(self, user_id):
        return []


async def _con_apple(uow):
    user = cuenta()
    async with uow:
        await uow.users.save(user)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(
                user.id,
                OAuthProvider.APPLE,
                "apple-sub-1",
                "ana@example.com",
                refresh_token_cifrado=cifrado().cifra(
                    "rt-1", contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE
                ),
                client_id=SERVICES_ID,
                is_private_email=False,
            )
        )
    return user


def _borrado(uow, apple) -> AdminDeleteUserUseCase:
    return AdminDeleteUserUseCase(
        uow,
        AnonimizaLaCuenta(_NadaLaRetiene(), []),
        security_audit=MagicMock(),
        quick_match_purge=AsyncMock(),
        revocaciones=IntentaLasRevocaciones(uow, apple, cifrado()),
        reloj=lambda: datetime(2026, 12, 3),
    )


async def _cola(uow):
    async with uow:
        return await uow.apple_revocations.find_pendientes(10)


async def test_delete_account_with_apple_revokes_after_commit_and_dequeues():
    """
    Given: Una cuenta con Apple (con token) que nada retiene
    When: El administrador la borra
    Then: Apple revoca ese token y la cola queda vacía
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    user = await _con_apple(uow)

    await _borrado(uow, apple).execute(str(user.id), actor_user_id="admin")

    assert apple.revocados == [("rt-1", SERVICES_ID)]
    assert await _cola(uow) == []


async def test_delete_account_when_apple_fails_keeps_it_queued():
    """
    Given: Una cuenta con Apple y Apple que no revoca
    When: Se borra
    Then: Borrada igual (anonimizada) y la revocación sigue en la cola
    """
    uow = InMemoryUnitOfWork()
    user = await _con_apple(uow)

    await _borrado(uow, AppleFalso(falla_la_revocacion=True)).execute(
        str(user.id), actor_user_id="admin"
    )

    async with uow:
        borrada = await uow.users.find_by_id(user.id)
    assert borrada.is_anonymized
    assert len(await _cola(uow)) == 1
