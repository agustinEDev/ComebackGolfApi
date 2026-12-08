"""
La inactividad NO quita el token de avisos (ADR-063, decisión del dueño del 3 dic 2026,
que corrige la anterior): la sesión caduca a las 24 h igual, pero el teléfono sigue
recibiendo avisos, y tocar uno lleva a entrar otra vez.

    #   dónde se ve la inactividad                               | token
    ----|-----------------------------------------------------|----------------------------
    I1  un refresco de un dispositivo que lleva 25 h sin usarse  | sigue (SESSION_IDLE)
    I2  volver a entrar con ese dispositivo (`_reanuda`)          | sigue, y la app lo puede
                                                                  |   volver a mandar
    I3  la limpieza de cada hora                                  | solo fuera el del revocado
    I4  un refresco de un dispositivo en uso                      | sigue
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from src.modules.user.application.dto.device_dto import (
    PurgeStaleSessionsRequestDTO,
    RegisterDeviceRequestDTO,
)
from src.modules.user.application.dto.push_token_dto import RegisterPushTokenRequestDTO
from src.modules.user.application.dto.user_dto import RefreshAccessTokenRequestDTO
from src.modules.user.application.use_cases.purge_stale_sessions_use_case import (
    PurgeStaleSessionsUseCase,
)
from src.modules.user.application.use_cases.refresh_access_token_use_case import (
    RefreshAccessTokenUseCase,
    RefreshRejectedError,
)
from src.modules.user.application.use_cases.register_device_use_case import RegisterDeviceUseCase
from src.modules.user.application.use_cases.register_push_token_use_case import (
    RegisterPushTokenUseCase,
)
from src.modules.user.domain.entities.refresh_token import RefreshToken
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.push_token import PushPlatform, PushToken
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.security.security_audit_logger import SecurityAuditLogger
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Version/18.1 Mobile/15E148 Safari/604.1"
IP = "203.0.113.7"
JWT = "refresco-de-prueba"


async def _con_token(uow, usuario, agente=IPHONE, token="ab" * 32, horas_sin_uso=0) -> UserDevice:
    dispositivo = UserDevice.create(usuario.id, DeviceFingerprint.create(agente, IP))
    dispositivo._last_used_at = ahora_utc_sin_zona() - timedelta(hours=horas_sin_uso)
    await uow.user_devices.save(dispositivo)
    await uow.push_tokens.save_for_device(
        dispositivo.id, PushToken.crear("IOS", token, None), datetime(2026, 12, 1)
    )
    return dispositivo


async def _escena(horas_sin_uso: int):
    uow = InMemoryUnitOfWork()
    usuario = User.create(
        first_name="Ana",
        last_name="Pérez",
        email_str="ana@example.com",
        plain_password="SecureP@ssw0rd123!",
    )
    await uow.users.save(usuario)
    dispositivo = await _con_token(uow, usuario, horas_sin_uso=horas_sin_uso)
    await uow.refresh_tokens.save(
        RefreshToken.create(
            user_id=usuario.id, token=JWT, device_id=dispositivo.id, expires_in_days=7
        )
    )
    return uow, usuario, dispositivo


def _refresco(uow, usuario) -> RefreshAccessTokenUseCase:
    tokens = Mock()
    tokens.verify_refresh_token.return_value = {"sub": str(usuario.id.value), "type": "refresh"}
    tokens.refresh_token_expired.return_value = False
    tokens.create_access_token.return_value = "acceso"
    tokens.create_csrf_token.return_value = "csrf"
    tokens.create_refresh_token.return_value = "refresco-rotado"
    return RefreshAccessTokenUseCase(
        uow, tokens, security_audit=SecurityAuditLogger(), aviso_de_cierre=AsyncMock()
    )


async def test_refresh_of_idle_device_keeps_its_push_token():
    """
    I1. Given un iPhone con token que lleva 25 h sin usarse
    When: Refresca
    Then: SESSION_IDLE, pero el iPhone conserva su token
    """
    uow, usuario, dispositivo = await _escena(horas_sin_uso=25)
    refresco = _refresco(uow, usuario)

    with pytest.raises(RefreshRejectedError):
        await refresco.execute(RefreshAccessTokenRequestDTO(user_agent=IPHONE), JWT)

    assert await uow.push_tokens.find_by_device(dispositivo.id) is not None


async def test_refresh_of_device_in_use_keeps_its_push_token():
    """
    I4. Given un iPhone con token usado hace una hora
    When: Refresca
    Then: Conserva el token
    """
    uow, usuario, dispositivo = await _escena(horas_sin_uso=1)
    refresco = _refresco(uow, usuario)

    await refresco.execute(RefreshAccessTokenRequestDTO(user_agent=IPHONE), JWT)

    assert await uow.push_tokens.find_by_device(dispositivo.id) is not None


async def test_login_again_on_idle_device_keeps_token_and_can_register_again():
    """
    I2. Given un iPhone con token que lleva 25 h sin usarse
    When: Vuelve a entrar desde él (se reanuda el dispositivo) y la app manda otro token
          con el acceso nuevo
    Then: Conservó el suyo mientras tanto, y el nuevo se guarda: la inactividad no cierra
          las sesiones del dispositivo, así que su acceso nuevo vale
    """
    uow, usuario, dispositivo = await _escena(horas_sin_uso=25)

    respuesta = await RegisterDeviceUseCase(uow).execute(
        RegisterDeviceRequestDTO(user_id=str(usuario.id.value), user_agent=IPHONE, ip_address=IP)
    )
    conservado = await uow.push_tokens.find_by_device(dispositivo.id)
    await RegisterPushTokenUseCase(
        uow, plataformas=frozenset(PushPlatform), security_audit=Mock()
    ).execute(
        RegisterPushTokenRequestDTO(
            user_id=str(usuario.id.value),
            device_id=respuesta.device_id,
            access_issued_at=datetime.now(UTC).timestamp(),
            platform="IOS",
            token="ef" * 32,
        )
    )

    assert respuesta.device_id == str(dispositivo.id.value)
    assert conservado is not None
    assert (await uow.push_tokens.find_by_device(dispositivo.id)).value == "ef" * 32


async def test_hourly_cleanup_removes_only_tokens_of_revoked_devices():
    """
    I3. Given un dispositivo en uso, uno con 25 h sin usarse y uno revocado, cada uno con
        su token
    When: Pasa la limpieza de cada hora
    Then: Solo pierde el suyo el revocado, y dice cuántos quitó
    """
    uow, usuario, en_uso = await _escena(horas_sin_uso=1)
    inactivo = await _con_token(uow, usuario, "Mozilla/5.0 (iPad) Mobile", "cd" * 32, 25)
    revocado = await _con_token(uow, usuario, "Mozilla/5.0 (Mac) Safari", "ef" * 32, 1)
    revocado.revoke()
    await uow.user_devices.save(revocado)

    resumen = await PurgeStaleSessionsUseCase(uow).execute(
        PurgeStaleSessionsRequestDTO(ahora=ahora_utc_sin_zona())
    )

    assert resumen.avisos == 1
    assert await uow.push_tokens.find_by_device(en_uso.id) is not None
    assert await uow.push_tokens.find_by_device(inactivo.id) is not None
    assert uow.push_tokens._tokens.get(revocado.id) is None
