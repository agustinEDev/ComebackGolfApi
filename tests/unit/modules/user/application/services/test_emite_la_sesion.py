"""
La sesión de quien entra con un proveedor, con uno de prueba que no es Google: la
desactivada no entra; con el vínculo en su sitio, tokens y log; si se lo quitaron a la
vez, sin sesión y con el motivo nombrando al proveedor.
"""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.modules.user.application.dto.device_dto import RegisterDeviceResponseDTO
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.services.emite_la_sesion import (
    DatosDeLaPeticion,
    EmiteLaSesion,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.exceptions import AccountDeactivatedException
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.infrastructure.security.jwt_handler import JWTTokenService
from tests.unit.modules.user.application.services._proveedor_de_prueba import OTRO

pytestmark = pytest.mark.asyncio

IDENTIDAD = IdentidadExterna(
    provider=OTRO,
    subject="otro-de-ana",
    email="ana@example.com",
    email_verified=True,
    first_name="Ana",
    last_name="Dueña",
)
PETICION = DatosDeLaPeticion(
    ip_address="203.0.113.7",
    user_agent="Safari",
    device_id_from_cookie=None,
    installed_app=False,
    country_code=None,
)


async def _ana(uow, vinculada=True) -> User:
    ana = User.create_from_oauth(
        first_name="Ana", last_name="Dueña", email_str="ana@example.com", email_verified=True
    )
    async with uow:
        await uow.users.save(ana)
        if vinculada:
            await uow.oauth_accounts.save(
                UserOAuthAccount.create(
                    user_id=ana.id,
                    provider=OTRO,
                    provider_user_id=IDENTIDAD.subject,
                    provider_email=IDENTIDAD.email,
                )
            )
    return ana


@pytest.fixture
def uow():
    return InMemoryUnitOfWork()


@pytest.fixture
def auditoria():
    return MagicMock()


@pytest.fixture
def emisor(uow, auditoria):
    registro = AsyncMock()
    registro.execute.return_value = RegisterDeviceResponseDTO(
        device_id=str(uuid.uuid4()), is_new_device=False, message="Conocido"
    )
    return EmiteLaSesion(uow, JWTTokenService(), registro, AsyncMock(), security_audit=auditoria)


def _intento(auditoria) -> dict:
    auditoria.log_login_attempt.assert_called_once()
    return auditoria.log_login_attempt.call_args.kwargs


async def test_with_the_link_in_place_it_issues_the_session(emisor, uow, auditoria):
    """
    Given: La cuenta activa, vinculada a la identidad del otro proveedor
    When: Se emite la sesión
    Then: Tokens y su refresh guardado, y el acceso bueno al log con el correo
    """
    ana = await _ana(uow)

    sesion = await emisor.emite(ana, IDENTIDAD, PETICION, es_alta=False)

    assert sesion.access_token and sesion.refresh_token and sesion.csrf_token
    async with uow:
        assert await uow.refresh_tokens.find_all_by_user(ana.id)
    assert _intento(auditoria) == {
        "user_id": str(ana.id.value),
        "email": "ana@example.com",
        "success": True,
        "failure_reason": None,
        "ip_address": "203.0.113.7",
        "user_agent": "Safari",
    }


async def test_link_removed_at_the_same_time_gives_no_session(emisor, uow, auditoria):
    """
    Given: La cuenta activa, sin el vínculo (se lo quitaron a la vez)
    When: Se emite la sesión
    Then: Sin sesión, con el motivo que nombra al proveedor, también en el log
    """
    ana = await _ana(uow, vinculada=False)

    with pytest.raises(ValueError, match="Otro unlinked during sign-in"):
        await emisor.emite(ana, IDENTIDAD, PETICION, es_alta=False)

    async with uow:
        assert not await uow.refresh_tokens.find_all_by_user(ana.id)
    assert _intento(auditoria)["failure_reason"] == "Otro unlinked during sign-in"


async def test_a_deactivated_account_does_not_get_in(emisor, uow, auditoria):
    """
    Given: La cuenta desactivada
    When: Se emite la sesión
    Then: 403 (AccountDeactivatedException), sin dispositivo y con el rechazo en el log
    """
    ana = await _ana(uow)
    ana.deactivate()

    with pytest.raises(AccountDeactivatedException):
        await emisor.emite(ana, IDENTIDAD, PETICION, es_alta=False)

    emisor._register_device_use_case.execute.assert_not_called()
    assert _intento(auditoria)["failure_reason"] == "Account deactivated by admin"
