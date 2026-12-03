"""
Los borrados que pidió Apple y esperaban (ADR-062): BorradoPorApple.borra_las_pendientes.

| Caso | Pendiente                                  | Resultado                             |
|------|--------------------------------------------|---------------------------------------|
| P1   | nada la retiene, sin forma de entrar       | borrada como la borra su dueño        |
|      |                                            | (deleted_via_apple), con su correo    |
| P2   | algo la retiene todavía                    | sigue pendiente; nada más             |
| P3   | se puso contraseña                         | ya no pendiente; no se borra          |
| P4   | vinculó otro proveedor                     | ya no pendiente; no se borra          |
| P5   | sin la marca                               | nada                                  |
| P6   | una falla                                  | las demás, igual                      |
"""

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.services.borrado_por_apple import BorradoPorApple
from src.modules.user.application.services.remata_el_borrado import RemataElBorrado
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.account_blocker import (
    AccountBlocker,
    BlockerRole,
    BlockerType,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.unit.modules.user.apple_de_prueba import cuenta

pytestmark = pytest.mark.asyncio

AHORA = ahora_utc_sin_zona()


class _Actividad:
    def __init__(self, retenidas=()):
        self.retenidas = set(retenidas)

    async def lo_que_la_retiene(self, user_id):
        if user_id not in self.retenidas:
            return []
        return [AccountBlocker(BlockerType.COMPETITION, "c-1", "Copa", BlockerRole.ENROLLED)]


class _Nada:
    async def borra_los_de(self, user_id):
        return {}


def _borrado(retenidas=(), email=None, audit=None) -> BorradoPorApple:
    return BorradoPorApple(
        AnonimizaLaCuenta(_Actividad(retenidas), [_Nada()]),
        RemataElBorrado(
            email_service=email or AsyncMock(),
            buzon=AsyncMock(),
            security_audit=audit or MagicMock(),
            quick_match_purge=AsyncMock(),
        ),
    )


async def _pendiente(uow, email="ana@example.com", *, hace=timedelta(days=1), **kwargs):
    user = cuenta(email, con_contrasena=False, **kwargs)
    user.apunta_el_borrado_de_apple(AHORA - hace)
    async with uow:
        await uow.users.save(user)
    return user


async def _guardada(uow, user):
    async with uow:
        return await uow.users.find_by_id(user.id)


async def test_p1_a_pending_account_nothing_holds_is_deleted_like_by_its_owner():
    """Given una pendiente que ya nada retiene / When el repaso / Then borrada, con su rastro."""
    uow, email, audit = InMemoryUnitOfWork(), AsyncMock(), MagicMock()
    user = await _pendiente(uow)

    borradas = await _borrado(email=email, audit=audit).borra_las_pendientes(uow)

    assert borradas == 1
    guardada = await _guardada(uow, user)
    assert guardada.is_anonymized and guardada.apple_deletion_requested_at is None
    assert audit.log_account_deleted_by_owner.call_args.kwargs["outcome"] == "deleted_via_apple"
    email.send_account_deleted_notice.assert_awaited_once_with("ana@example.com", "Ana")


async def test_p2_a_pending_account_still_held_stays_pending():
    """Given una pendiente que algo retiene / When el repaso / Then sigue pendiente."""
    uow, email = InMemoryUnitOfWork(), AsyncMock()
    user = await _pendiente(uow)

    borradas = await _borrado(retenidas=[user.id], email=email).borra_las_pendientes(uow)

    assert borradas == 0
    guardada = await _guardada(uow, user)
    assert not guardada.is_anonymized and guardada.apple_deletion_requested_at is not None
    email.send_account_deleted_notice.assert_not_awaited()


async def test_p3_a_pending_account_that_set_a_password_is_kept():
    """Given una pendiente que se puso contraseña / When el repaso / Then ya no se borra."""
    uow = InMemoryUnitOfWork()
    user = await _pendiente(uow)
    async with uow:
        guardada = await uow.users.find_by_id_for_update(user.id)
        guardada.change_password("SecureP@ssw0rd123!")
        await uow.users.save(guardada)

    assert await _borrado().borra_las_pendientes(uow) == 0

    guardada = await _guardada(uow, user)
    assert not guardada.is_anonymized and guardada.apple_deletion_requested_at is None


async def test_p4_a_pending_account_that_linked_another_provider_is_kept():
    """Given una pendiente que vinculó Google / When el repaso / Then ya no se borra."""
    uow = InMemoryUnitOfWork()
    user = await _pendiente(uow)
    async with uow:
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(user.id, OAuthProvider.GOOGLE, "g", "ana@example.com")
        )

    assert await _borrado().borra_las_pendientes(uow) == 0

    guardada = await _guardada(uow, user)
    assert not guardada.is_anonymized and guardada.apple_deletion_requested_at is None


async def test_p5_accounts_without_the_mark_are_not_touched():
    """Given una cuenta sin la marca / When el repaso / Then nada."""
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    async with uow:
        await uow.users.save(user)

    assert await _borrado().borra_las_pendientes(uow) == 0
    assert not (await _guardada(uow, user)).is_anonymized


async def test_p6_one_failing_does_not_stop_the_others():
    """Given dos pendientes y la primera revienta al bloquearla / When el repaso / Then la otra."""
    uow = InMemoryUnitOfWork()
    primera = await _pendiente(uow, "una@example.com", hace=timedelta(days=2))
    segunda = await _pendiente(uow, "otra@example.com")
    bloquea = uow.users.find_by_id_for_update

    async def revienta_con_la_primera(user_id):
        if user_id == primera.id:
            raise RuntimeError("db")
        return await bloquea(user_id)

    uow.users.find_by_id_for_update = revienta_con_la_primera

    assert await _borrado().borra_las_pendientes(uow) == 1

    uow.users.find_by_id_for_update = bloquea
    assert (await _guardada(uow, segunda)).is_anonymized
    assert not (await _guardada(uow, primera)).is_anonymized


async def test_p7_a_mark_cleared_between_the_list_and_the_lock_is_not_deleted():
    """
    Given: Una cuenta listada como pendiente cuya marca ya no está al bloquearla (otro
           proceso la repasó a la vez)
    When: El repaso
    Then: No se borra
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    async with uow:
        await uow.users.save(user)

    async def listada(_limite):
        return [user.id]

    uow.users.find_ids_with_apple_deletion_pending = listada

    assert await _borrado().borra_las_pendientes(uow) == 0
    assert not (await _guardada(uow, user)).is_anonymized
