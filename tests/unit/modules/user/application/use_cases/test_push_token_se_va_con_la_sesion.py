"""
El token de avisos se va con la sesión que lo puso (ADR-063, casos 7 y 8).

    #   cierre                                        | token
    ----|---------------------------------------------|---------------------------------
    7a  cerrar sesión en el dispositivo               | el suyo fuera; el de otro sigue
    7b  cerrar sesión con el token de refresco        | el suyo fuera
    7c  revocar un dispositivo                        | el suyo fuera; el de otro sigue
    7d  revocar el dispositivo por robo del refresco  | el suyo fuera
    7e  la sesión nueva que no se llega a guardar     | el del dispositivo nuevo fuera
    8a  cerrar todas las sesiones (desactivar, etc.)  | todos los de la cuenta fuera
    8b  cambiar la contraseña                         | todos los de la cuenta fuera
                                                        (los de otra cuenta siguen)
"""

from datetime import datetime
from unittest.mock import AsyncMock, Mock

import pytest

from src.modules.user.application.dto.device_dto import RevokeDeviceRequestDTO
from src.modules.user.application.dto.user_dto import (
    LogoutRequestDTO,
    RefreshAccessTokenRequestDTO,
    UpdateSecurityRequestDTO,
)
from src.modules.user.application.services.guarda_la_sesion import guarda_la_sesion
from src.modules.user.application.services.revoca_sus_sesiones import revoca_sus_sesiones
from src.modules.user.application.use_cases.logout_user_use_case import LogoutUserUseCase
from src.modules.user.application.use_cases.refresh_access_token_use_case import (
    RefreshAccessTokenUseCase,
    RefreshRejectedError,
)
from src.modules.user.application.use_cases.revoke_device_use_case import RevokeDeviceUseCase
from src.modules.user.application.use_cases.update_security_use_case import (
    UpdateSecurityUseCase,
)
from src.modules.user.domain.entities.refresh_token import RefreshToken
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.push_token import PushToken
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.security.security_audit_logger import SecurityAuditLogger

pytestmark = pytest.mark.asyncio

CLAVE = "V@l1dP@ss123!"
AHORA = datetime(2026, 12, 3, 10, 0)


class _Escena:
    """Ana con un iPhone y un iPad, cada uno con su token, y Luis con el suyo."""

    async def monta(self) -> "_Escena":
        self.uow = InMemoryUnitOfWork()
        self.ana = User.create(
            first_name="Ana", last_name="Golf", email_str="ana@example.com", plain_password=CLAVE
        )
        self.luis = User.create(
            first_name="Luis", last_name="Golf", email_str="luis@example.com", plain_password=CLAVE
        )
        async with self.uow:
            await self.uow.users.save(self.ana)
            await self.uow.users.save(self.luis)
        self.iphone = await self._con_token(self.ana, "iPhone", "aa" * 32)
        self.ipad = await self._con_token(self.ana, "iPad", "bb" * 32)
        self.de_luis = await self._con_token(self.luis, "Android", "cc" * 32)
        return self

    async def _con_token(self, user: User, nombre: str, token: str) -> UserDevice:
        device = UserDevice.create(
            user.id, DeviceFingerprint.create(f"Mozilla/5.0 ({nombre}) Mobile Safari", "1.2.3.4")
        )
        async with self.uow:
            await self.uow.user_devices.save(device)
            await self.uow.push_tokens.save_for_device(
                device.id, PushToken.crear("IOS", token, None), AHORA
            )
        return device

    async def tiene_token(self, device: UserDevice) -> bool:
        return await self.uow.push_tokens.find_by_device(device.id) is not None


@pytest.fixture
async def e() -> _Escena:
    return await _Escena().monta()


async def test_logout_on_device_removes_its_token_only(e):
    """
    7a. Given: Ana con token en el iPhone y en el iPad
    When: Cierra sesión en el iPhone (el dispositivo de su acceso)
    Then: El iPhone se queda sin token; el iPad lo conserva
    """
    await LogoutUserUseCase(e.uow, security_audit=SecurityAuditLogger()).execute(
        LogoutRequestDTO(device_id=str(e.iphone.id.value)), str(e.ana.id.value)
    )

    assert not await e.tiene_token(e.iphone)
    assert await e.tiene_token(e.ipad)


async def test_logout_with_refresh_token_removes_its_device_token(e):
    """
    7b. Given: Ana con token en el iPhone y una sesión de refresco de ese iPhone
    When: Cierra sesión sin el dispositivo del acceso, con su token de refresco
    Then: El iPhone se queda sin token; el iPad lo conserva
    """
    async with e.uow:
        await e.uow.refresh_tokens.save(
            RefreshToken.create(e.ana.id, "jwt-iphone", device_id=e.iphone.id)
        )

    await LogoutUserUseCase(e.uow, security_audit=SecurityAuditLogger()).execute(
        LogoutRequestDTO(refresh_token="jwt-iphone"), str(e.ana.id.value)
    )

    assert not await e.tiene_token(e.iphone)
    assert await e.tiene_token(e.ipad)


async def test_revoke_device_removes_its_token_only(e):
    """
    7c. Given: Ana con token en el iPhone y en el iPad
    When: Revoca el iPhone desde el iPad
    Then: El iPhone se queda sin token; el iPad lo conserva
    """
    await RevokeDeviceUseCase(e.uow, Mock()).execute(
        RevokeDeviceRequestDTO(
            user_id=str(e.ana.id.value),
            device_id=str(e.iphone.id.value),
            current_device_id=str(e.ipad.id.value),
        )
    )

    assert not await e.tiene_token(e.iphone)
    assert await e.tiene_token(e.ipad)


async def test_new_session_not_saved_removes_new_device_token(e):
    """
    7e. Given: Una sesión nueva en el iPhone que no pasa la comprobación final
    When: Se revoca el dispositivo nuevo
    Then: Se va también su token
    """

    async def no_vale(_):
        return "Cuenta desactivada"

    async def guarda():
        raise AssertionError("no se guarda")

    await guarda_la_sesion(e.uow, e.ana.id, no_vale, guarda, e.iphone.id)

    assert not await e.tiene_token(e.iphone)
    assert await e.tiene_token(e.ipad)


async def test_revoke_all_sessions_removes_every_token_of_the_account(e):
    """
    8a. Given: Ana con dos tokens y Luis con uno
    When: Se cierran todas las sesiones de Ana
    Then: Ana no tiene ninguno; Luis conserva el suyo
    """
    async with e.uow:
        await revoca_sus_sesiones(e.uow, e.ana.id)

    assert not await e.tiene_token(e.iphone)
    assert not await e.tiene_token(e.ipad)
    assert await e.tiene_token(e.de_luis)


async def test_password_change_removes_every_token_of_the_account(e):
    """
    8b. Given: Ana con dos tokens y Luis con uno
    When: Ana cambia la contraseña
    Then: Ana no tiene ninguno (la app lo vuelve a mandar al abrirse); Luis sigue
    """
    await UpdateSecurityUseCase(e.uow, security_audit=SecurityAuditLogger()).execute(
        str(e.ana.id.value),
        UpdateSecurityRequestDTO(
            current_password=CLAVE,
            new_email=None,
            new_password="N3wS3cur3P@ss!",
            confirm_password="N3wS3cur3P@ss!",
        ),
    )

    assert not await e.tiene_token(e.iphone)
    assert not await e.tiene_token(e.ipad)
    assert await e.tiene_token(e.de_luis)


async def test_refresh_reuse_removes_device_token(e):
    """
    7d. Given: El iPhone de Ana con token
    When: Se detecta el robo de su refresco y se revoca el dispositivo
    Then: El iPhone se queda sin token; el iPad lo conserva
    """
    caso = RefreshAccessTokenUseCase(
        e.uow, Mock(), security_audit=Mock(), aviso_de_cierre=AsyncMock()
    )
    with pytest.raises(RefreshRejectedError):
        await caso._cierra_por_robo(e.iphone, e.ana, RefreshAccessTokenRequestDTO())

    assert not await e.tiene_token(e.iphone)
    assert await e.tiene_token(e.ipad)
