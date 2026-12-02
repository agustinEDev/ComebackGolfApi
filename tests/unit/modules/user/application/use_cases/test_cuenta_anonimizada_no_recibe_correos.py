"""
Una cuenta borrada (anonimizada) no recibe correos de la cuenta (revisión del 2 dic 2026).

Su correo de ahora (`deleted-<id>@deleted.example`) se deduce de su id, que es público.
Pedir con él un restablecimiento o un reenvío de la verificación responde lo mismo que un
correo desconocido, y no genera ningún enlace.

| Caso | Situación                                  | Resultado                                   |
|------|--------------------------------------------|---------------------------------------------|
| R1   | «olvidé mi contraseña» con su correo        | respuesta genérica, sin enlace ni correo   |
| R2   | reenviar la verificación con su correo      | el error genérico de un correo desconocido |
"""

from unittest.mock import AsyncMock, Mock

import pytest

from src.modules.user.application.dto.user_dto import RequestPasswordResetRequestDTO
from src.modules.user.application.use_cases.request_password_reset_use_case import (
    RequestPasswordResetUseCase,
)
from src.modules.user.application.use_cases.resend_verification_email_use_case import (
    GENERIC_ERROR_MESSAGE,
    ResendVerificationEmailUseCase,
    ResendVerificationError,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio


async def _anonimizada(uow: InMemoryUnitOfWork) -> User:
    user = User.create(
        first_name="Carlos",
        last_name="Ruiz",
        email_str="carlos@test.com",
        plain_password="Secure!Pw2026x",
    )
    user.anonimiza(ahora_utc_sin_zona())
    async with uow:
        await uow.users.save(user)
    return user


async def test_pedir_el_restablecimiento_de_una_anonimizada_no_hace_nada():
    """
    Given: Una cuenta anonimizada
    When: Alguien pide «olvidé mi contraseña» con su correo de ahora
    Then: La misma respuesta que con un correo desconocido; ningún enlace ni correo
    """
    uow = InMemoryUnitOfWork()
    user = await _anonimizada(uow)
    correo = Mock()
    correo.send_password_reset_email = AsyncMock(return_value=True)
    caso = RequestPasswordResetUseCase(
        uow, correo, frontend_url="http://localhost:5173", security_audit=Mock()
    )
    desconocido = await caso.execute(RequestPasswordResetRequestDTO(email="nadie@test.com"))

    respuesta = await caso.execute(RequestPasswordResetRequestDTO(email=str(user.email)))

    assert respuesta.message == desconocido.message
    correo.send_password_reset_email.assert_not_awaited()
    async with uow:
        guardada = await uow.users.find_by_id(user.id)
    assert guardada.password_reset_token is None


async def test_reenviar_la_verificacion_de_una_anonimizada_da_el_error_generico():
    """
    Given: Una cuenta anonimizada (sin verificar: lo dejó así al anonimizarla)
    When: Se pide reenviar la verificación a su correo de ahora
    Then: El error genérico de un correo desconocido, sin enviar nada
    """
    uow = InMemoryUnitOfWork()
    user = await _anonimizada(uow)
    correo = Mock()
    correo.send_verification_email = AsyncMock(return_value=True)

    with pytest.raises(ResendVerificationError) as error:
        await ResendVerificationEmailUseCase(uow, correo).execute(str(user.email))

    assert str(error.value) == GENERIC_ERROR_MESSAGE
    correo.send_verification_email.assert_not_awaited()
    async with uow:
        guardada = await uow.users.find_by_id(user.id)
    assert guardada.verification_token is None
