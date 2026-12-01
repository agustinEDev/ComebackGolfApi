"""
Pedir el código para borrar una cuenta sin contraseña (1 dic 2026):
RequestAccountDeletionCodeUseCase.

| Caso | Situación                      | Resultado                                              |
|------|--------------------------------|--------------------------------------------------------|
| C1   | cuenta solo de Google          | se guarda el hash (no el código) 15 min y sale el correo |
| C2   | cuenta con contraseña          | AccountHasPasswordError; no sale nada                  |
| C3   | administrador                  | AdminCannotDeleteOwnAccountError; no sale nada         |
| C4   | el correo no sale              | DeletionCodeNotSentError; el código guardado no se dice |
"""

from unittest.mock import AsyncMock, Mock

import pytest

from src.modules.user.application.dto.account_deletion_dto import (
    RequestDeletionCodeRequestDTO,
)
from src.modules.user.application.use_cases.request_account_deletion_code_use_case import (
    DeletionCodeNotSentError,
    RequestAccountDeletionCodeUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.exceptions import (
    AccountHasPasswordError,
    AdminCannotDeleteOwnAccountError,
)
from src.modules.user.domain.value_objects.codigo_de_borrado import codigo_casa
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio

AHORA = ahora_utc_sin_zona()


async def _escenario(con_contrasena: bool = False, admin: bool = False, envia: bool = True):
    uow = InMemoryUnitOfWork()
    if con_contrasena:
        user = User.create(
            first_name="Carlos",
            last_name="Ruiz",
            email_str="carlos@test.com",
            plain_password="SecureP@ssw0rd123",
        )
    else:
        user = User.create_from_oauth(
            first_name="Ana", last_name="Google", email_str="ana.g@example.com"
        )
    user.set_is_admin(admin)
    async with uow:
        await uow.users.save(user)
    correo = Mock()
    correo.send_account_deletion_code = AsyncMock(return_value=envia)
    caso = RequestAccountDeletionCodeUseCase(uow, correo, reloj=lambda: AHORA)
    return uow, user, correo, caso


async def test_pedir_el_codigo_sin_contrasena_guarda_su_hash_y_lo_manda_por_correo():
    """
    Given: Una cuenta solo de Google
    When: Pide el código de borrado
    Then: El correo lleva un código de 6 cifras; se guarda su hash (no el código), que
          casa con él, caduca en 15 minutos y empieza sin fallos
    """
    uow, user, correo, caso = await _escenario()

    respuesta = await caso.execute(RequestDeletionCodeRequestDTO(user_id=str(user.id)))

    assert respuesta.message
    correo.send_account_deletion_code.assert_awaited_once()
    destino, nombre, codigo = correo.send_account_deletion_code.call_args.args
    assert (destino, nombre) == ("ana.g@example.com", "Ana")
    assert len(codigo) == 6 and codigo.isdigit()
    async with uow:
        guardada = await uow.users.find_by_id(user.id)
    assert guardada.deletion_code_hash != codigo
    assert codigo_casa(codigo, guardada.deletion_code_hash)
    assert guardada.codigo_de_borrado_vigente(AHORA) == guardada.deletion_code_hash
    assert guardada.deletion_code_attempts == 0


async def test_pedir_el_codigo_con_contrasena_se_rechaza():
    """
    Given: Una cuenta con contraseña
    When: Pide el código
    Then: AccountHasPasswordError: se confirma con la contraseña; ni correo ni código
    """
    _, user, correo, caso = await _escenario(con_contrasena=True)

    with pytest.raises(AccountHasPasswordError):
        await caso.execute(RequestDeletionCodeRequestDTO(user_id=str(user.id)))

    correo.send_account_deletion_code.assert_not_awaited()
    assert user.deletion_code_hash is None


async def test_pedir_el_codigo_siendo_administrador_se_rechaza():
    """
    Given: Un administrador sin contraseña
    When: Pide el código
    Then: AdminCannotDeleteOwnAccountError; ni correo ni código
    """
    _, user, correo, caso = await _escenario(admin=True)

    with pytest.raises(AdminCannotDeleteOwnAccountError):
        await caso.execute(RequestDeletionCodeRequestDTO(user_id=str(user.id)))

    correo.send_account_deletion_code.assert_not_awaited()
    assert user.deletion_code_hash is None


async def test_pedir_el_codigo_con_el_correo_caido_lo_dice():
    """
    Given: El proveedor de correo no acepta el envío
    When: Se pide el código
    Then: DeletionCodeNotSentError (la ruta da 502): el usuario sabe que no le llegará
    """
    _, user, _, caso = await _escenario(envia=False)

    with pytest.raises(DeletionCodeNotSentError):
        await caso.execute(RequestDeletionCodeRequestDTO(user_id=str(user.id)))
