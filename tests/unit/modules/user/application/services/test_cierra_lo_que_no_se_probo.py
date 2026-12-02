"""
La toma de una cuenta sin verificar quita TODOS sus vínculos con proveedores (#749),
no solo el de Google: con un segundo proveedor, la regla sigue valiendo. Y deja el del
que demuestra el correo (`salvo`), si ya estuviera.
"""

import pytest

from src.modules.user.application.services.cierra_lo_que_no_se_probo import (
    cierra_lo_que_no_se_probo,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.application.services._proveedor_de_prueba import OTRO

pytestmark = pytest.mark.asyncio


async def _cuenta_con_vinculos(uow, *vinculos) -> User:
    """Una cuenta sin verificar con esos vínculos (proveedor, id)."""
    cuenta = User.create(
        first_name="Ana",
        last_name="Dueña",
        email_str="ana@example.com",
        plain_password="SecureP@ssw0rd123!",
    )
    async with uow:
        await uow.users.save(cuenta)
        for proveedor, sub in vinculos:
            await uow.oauth_accounts.save(
                UserOAuthAccount.create(
                    user_id=cuenta.id,
                    provider=proveedor,
                    provider_user_id=sub,
                    provider_email="ana@example.com",
                )
            )
    return cuenta


async def _vinculos(uow, cuenta) -> set:
    async with uow:
        return {
            (v.provider, v.provider_user_id)
            for v in await uow.oauth_accounts.find_by_user_id(cuenta.id)
        }


async def test_claim_removes_the_links_of_every_provider():
    """
    Given: Una cuenta sin verificar con un Google y otro proveedor que dejó quien la creó
    When: Alguien demuestra el correo
    Then: Se quitan los dos, y se dice de qué proveedores
    """
    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta_con_vinculos(uow, (OAuthProvider.GOOGLE, "g-1"), (OTRO, "o-1"))

    async with uow:
        cerrado = await cierra_lo_que_no_se_probo(uow, cuenta.id)

    assert await _vinculos(uow, cuenta) == set()
    assert set(cerrado.proveedores_quitados) == {OAuthProvider.GOOGLE, OTRO}
    assert cerrado.vinculos_quitados == 2


async def test_claim_keeps_only_the_link_of_who_proves_the_email():
    """
    Given: Una cuenta con un Google y el vínculo del otro proveedor con el que se demuestra
    When: Se cierra lo que no se probó, salvo ese vínculo
    Then: Se queda solo ese; el Google, fuera
    """
    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta_con_vinculos(uow, (OAuthProvider.GOOGLE, "g-1"), (OTRO, "o-1"))

    async with uow:
        cerrado = await cierra_lo_que_no_se_probo(uow, cuenta.id, salvo=(OTRO, "o-1"))

    assert await _vinculos(uow, cuenta) == {(OTRO, "o-1")}
    assert cerrado.proveedores_quitados == (OAuthProvider.GOOGLE,)


async def test_claim_with_the_same_provider_but_another_id_removes_it():
    """
    Given: Una cuenta con un vínculo del otro proveedor con OTRO id (el de quien la creó)
    When: Se cierra salvo el vínculo de quien demuestra el correo (mismo proveedor)
    Then: Se quita igual: el `salvo` es por proveedor e id, no solo por proveedor
    """
    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta_con_vinculos(uow, (OTRO, "o-del-otro"))

    async with uow:
        cerrado = await cierra_lo_que_no_se_probo(uow, cuenta.id, salvo=(OTRO, "o-1"))

    assert await _vinculos(uow, cuenta) == set()
    assert cerrado.proveedores_quitados == (OTRO,)


async def test_claim_without_links_removes_nothing():
    """
    Given: Una cuenta sin vínculos
    When: Se cierra lo que no se probó
    Then: Nada que quitar: cero vínculos
    """
    uow = InMemoryUnitOfWork()
    cuenta = await _cuenta_con_vinculos(uow)

    async with uow:
        cerrado = await cierra_lo_que_no_se_probo(uow, cuenta.id)

    assert cerrado.proveedores_quitados == ()
    assert cerrado.vinculos_quitados == 0
