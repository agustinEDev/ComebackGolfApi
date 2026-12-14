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
| P6   | una falla                                  | las demás, igual; cuenta como fallida |
| P7   | la marca ya no está al bloquearla          | nada                                  |
| P8   | volvió a entrar con un Apple ID NUEVO      | ya no pendiente; no se borra          |
| P9   | administrador                              | ya no pendiente; no se borra          |
| P10  | más de una página, las primeras retenidas  | se repasan todas: ninguna se queda    |
|      |                                            | siempre fuera                         |
| P11  | lo de después del borrado revienta         | el repaso sigue; cuenta como borrada  |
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

    async def retira_sus_solicitudes(self, user_id):
        return 0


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

    repaso = await _borrado(email=email, audit=audit).borra_las_pendientes(uow)

    assert (repaso.borradas, repaso.fallidas) == (1, 0)
    guardada = await _guardada(uow, user)
    assert guardada.is_anonymized and guardada.apple_deletion_requested_at is None
    assert audit.log_account_deleted_by_owner.call_args.kwargs["outcome"] == "deleted_via_apple"
    email.send_account_deleted_notice.assert_awaited_once_with("ana@example.com", "Ana")


async def test_p2_a_pending_account_still_held_stays_pending():
    """Given una pendiente que algo retiene / When el repaso / Then sigue pendiente."""
    uow, email = InMemoryUnitOfWork(), AsyncMock()
    user = await _pendiente(uow)

    repaso = await _borrado(retenidas=[user.id], email=email).borra_las_pendientes(uow)

    assert repaso.borradas == 0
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

    assert (await _borrado().borra_las_pendientes(uow)).borradas == 0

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

    assert (await _borrado().borra_las_pendientes(uow)).borradas == 0

    guardada = await _guardada(uow, user)
    assert not guardada.is_anonymized and guardada.apple_deletion_requested_at is None


async def test_p5_accounts_without_the_mark_are_not_touched():
    """Given una cuenta sin la marca / When el repaso / Then nada."""
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    async with uow:
        await uow.users.save(user)

    assert (await _borrado().borra_las_pendientes(uow)).borradas == 0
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

    repaso = await _borrado().borra_las_pendientes(uow)
    assert (repaso.borradas, repaso.fallidas) == (1, 1)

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

    async def listada(_limite, after=None):
        return [user.id] if after is None else []

    uow.users.find_ids_with_apple_deletion_pending = listada

    assert (await _borrado().borra_las_pendientes(uow)).borradas == 0
    assert not (await _guardada(uow, user)).is_anonymized


async def test_p8_a_new_apple_id_with_the_same_email_cancels_the_pending_deletion():
    """
    Given: Una pendiente (su Apple de antes ya se quitó) que vuelve a entrar con un Apple ID
           NUEVO con el mismo correo (un vínculo de Apple nuevo)
    When: El repaso
    Then: No se borra y deja de estar pendiente: su dueño la quiere
    """
    uow = InMemoryUnitOfWork()
    user = await _pendiente(uow)
    async with uow:
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(
                user.id, OAuthProvider.APPLE, "apple-sub-NUEVO", "ana@example.com"
            )
        )

    assert (await _borrado().borra_las_pendientes(uow)).borradas == 0

    guardada = await _guardada(uow, user)
    assert not guardada.is_anonymized and guardada.apple_deletion_requested_at is None


async def test_p9_an_administrator_is_never_deleted_and_unmarked():
    """Given un administrador pendiente / When el repaso / Then ni se borra ni sigue pendiente."""
    uow = InMemoryUnitOfWork()
    user = await _pendiente(uow)
    async with uow:
        guardada = await uow.users.find_by_id_for_update(user.id)
        guardada.set_is_admin(True)
        await uow.users.save(guardada)

    assert (await _borrado().borra_las_pendientes(uow)).borradas == 0

    guardada = await _guardada(uow, user)
    assert not guardada.is_anonymized and guardada.apple_deletion_requested_at is None


async def test_p10_every_page_is_checked_so_none_starves():
    """
    Given: 130 pendientes: las 60 primeras por id, retenidas; las otras 70, libres
    When: Un repaso
    Then: Se borran las 70 libres (más de una página detrás de las retenidas); las 60
          siguen pendientes
    """
    uow = InMemoryUnitOfWork()
    pendientes = [await _pendiente(uow, f"p{n}@example.com") for n in range(130)]
    por_id = sorted(pendientes, key=lambda u: str(u.id.value))
    retenidas, libres = por_id[:60], por_id[60:]

    repaso = await _borrado(retenidas=[u.id for u in retenidas]).borra_las_pendientes(uow)

    assert (repaso.borradas, repaso.fallidas) == (70, 0)
    for user in libres:
        assert (await _guardada(uow, user)).is_anonymized
    for user in retenidas:
        guardada = await _guardada(uow, user)
        assert not guardada.is_anonymized and guardada.apple_deletion_requested_at is not None


async def test_p11_a_failure_after_the_commit_does_not_stop_the_sweep():
    """
    Given: Dos pendientes libres, y lo de después del borrado (correo, buzón...) que revienta
    When: El repaso
    Then: Las dos borradas (ya confirmadas), contadas como borradas y no como fallidas
    """
    uow = InMemoryUnitOfWork()
    una = await _pendiente(uow, "una@example.com")
    otra = await _pendiente(uow, "otra@example.com")
    borrado = _borrado()

    async def revienta(*_a, **_k):
        raise RuntimeError("smtp")

    borrado._remata.remata = revienta

    repaso = await borrado.borra_las_pendientes(uow)

    assert (repaso.borradas, repaso.fallidas) == (2, 0)
    assert (await _guardada(uow, una)).is_anonymized
    assert (await _guardada(uow, otra)).is_anonymized
