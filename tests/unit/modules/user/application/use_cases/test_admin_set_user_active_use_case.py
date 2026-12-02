"""Tests para AdminSetUserActiveUseCase."""

from unittest.mock import Mock

import pytest

from src.modules.user.application.use_cases.admin_set_user_active_use_case import (
    AdminSetUserActiveUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)

pytestmark = pytest.mark.asyncio


class TestAdminSetUserActiveUseCase:
    @pytest.fixture
    def uow(self):
        return InMemoryUnitOfWork()

    @pytest.fixture
    async def existing_user(self, uow):
        user = User.create(
            first_name="Carlos",
            last_name="Ruiz",
            email_str="carlos@test.com",
            plain_password="SecureP@ssw0rd123",
        )
        async with uow:
            await uow.users.save(user)
        return user

    async def test_deactivates_active_user(self, uow, existing_user):
        use_case = AdminSetUserActiveUseCase(uow, Mock())
        await use_case.execute(str(existing_user.id.value), False, actor_user_id="admin-id")

        async with uow:
            user = await uow.users.find_by_id(existing_user.id)
        assert user.is_active is False

    async def test_reactivates_deactivated_user(self, uow, existing_user):
        use_case = AdminSetUserActiveUseCase(uow, Mock())
        await use_case.execute(str(existing_user.id.value), False, actor_user_id="admin-id")
        await use_case.execute(str(existing_user.id.value), True, actor_user_id="admin-id")

        async with uow:
            user = await uow.users.find_by_id(existing_user.id)
        assert user.is_active is True

    async def test_is_idempotent_when_already_in_target_state(self, uow, existing_user):
        use_case = AdminSetUserActiveUseCase(uow, Mock())
        # Ya está activo por defecto: no debe lanzar al pedir is_active=True
        await use_case.execute(str(existing_user.id.value), True, actor_user_id="admin-id")

        async with uow:
            user = await uow.users.find_by_id(existing_user.id)
        assert user.is_active is True

    async def test_raises_when_user_not_found(self, uow):
        from uuid import uuid4

        use_case = AdminSetUserActiveUseCase(uow, Mock())
        with pytest.raises(UserNotFoundError):
            await use_case.execute(str(uuid4()), False, actor_user_id="admin-id")

    async def test_blocks_admin_from_deactivating_own_account(self, uow, existing_user):
        use_case = AdminSetUserActiveUseCase(uow, Mock())
        actor_id = str(existing_user.id.value)

        with pytest.raises(ValueError, match="cannot deactivate their own account"):
            await use_case.execute(actor_id, False, actor_user_id=actor_id)

        async with uow:
            user = await uow.users.find_by_id(existing_user.id)
        assert user.is_active is True

    async def test_allows_admin_to_reactivate_own_account(self, uow, existing_user):
        """El guard solo bloquea auto-desactivación; reactivar la propia cuenta es inofensivo."""
        use_case = AdminSetUserActiveUseCase(uow, Mock())
        actor_id = str(existing_user.id.value)
        await use_case.execute(actor_id, False, actor_user_id="other-admin-id")

        await use_case.execute(actor_id, True, actor_user_id=actor_id)

        async with uow:
            user = await uow.users.find_by_id(existing_user.id)
        assert user.is_active is True


@pytest.mark.asyncio
async def test_reactivar_una_cuenta_anonimizada_se_rechaza_sin_cambiar_nada():
    """
    Given: Una cuenta borrada por su dueño (anonimizada: «Jugador eliminado», inactiva)
    When: Un administrador la reactiva
    Then: AccountAnonymizedError (la ruta da 409 ACCOUNT_ANONYMIZED); sigue inactiva y
          nada queda en el log
    """
    from src.modules.user.domain.exceptions import AccountAnonymizedError
    from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

    uow = InMemoryUnitOfWork()
    user = User.create(
        first_name="Carlos",
        last_name="Ruiz",
        email_str="carlos.baja@test.com",
        plain_password="SecureP@ssw0rd123",
    )
    user.anonimiza(ahora_utc_sin_zona())
    async with uow:
        await uow.users.save(user)
    auditoria = Mock()

    with pytest.raises(AccountAnonymizedError):
        await AdminSetUserActiveUseCase(uow, auditoria).execute(
            str(user.id.value), True, actor_user_id="admin-id"
        )

    async with uow:
        guardada = await uow.users.find_by_id(user.id)
    assert guardada.is_active is False and guardada.is_anonymized
    auditoria.log_account_reactivated.assert_not_called()
