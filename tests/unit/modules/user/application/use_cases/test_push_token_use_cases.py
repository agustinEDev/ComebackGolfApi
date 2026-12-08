"""
Guardar y quitar el token de avisos del dispositivo actual (ADR-063).

Casos de la tabla aprobada (3 dic 2026):
- 1. Se guarda para el dispositivo de la sesión, nunca para otro.
- 2. Un segundo token del mismo dispositivo sustituye al primero.
- 3. El mismo token desde otra cuenta o dispositivo se mueve: deja el anterior.
- 4. Un token que no vale no se guarda.
- 6. Quitarlo deja el dispositivo sin token, y sin token no falla.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from src.modules.user.application.dto.push_token_dto import (
    DeletePushTokenRequestDTO,
    DeletePushTokenResponseDTO,
    RegisterPushTokenRequestDTO,
    RegisterPushTokenResponseDTO,
)
from src.modules.user.application.exceptions import (
    PushDeviceNotFoundError,
    PushPlatformUnavailableError,
)
from src.modules.user.application.use_cases.delete_push_token_use_case import (
    DeletePushTokenUseCase,
)
from src.modules.user.application.use_cases.register_push_token_use_case import (
    RegisterPushTokenUseCase,
)
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.push_token import (
    ApnsEnvironment,
    PushPlatform,
    PushTokenInvalidoError,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)

pytestmark = pytest.mark.asyncio

AHORA = datetime(2026, 12, 3, 10, 0)
TOKEN = "a1b2c3d4" * 8
OTRO_TOKEN = "f0e1d2c3" * 8


async def _dispositivo(uow: InMemoryUnitOfWork, user_id: UserId, agente: str) -> UserDevice:
    device = UserDevice.create(user_id, DeviceFingerprint.create(agente, "203.0.113.7"))
    await uow.user_devices.save(device)
    return device


# El `iat` del acceso de la sesión: ahora
EMITIDO = datetime.now(UTC).timestamp()


def _guardar(user_id: UserId, device: UserDevice, token: str = TOKEN, **extra):
    return RegisterPushTokenRequestDTO(
        user_id=str(user_id.value),
        device_id=str(device.id.value),
        access_issued_at=extra.pop("access_issued_at", EMITIDO),
        platform=extra.pop("platform", "IOS"),
        token=token,
        apns_environment=extra.pop("apns_environment", None),
    )


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork()


@pytest.fixture
def auditoria() -> Mock:
    return Mock()


@pytest.fixture
def registrar(uow, auditoria) -> RegisterPushTokenUseCase:
    return RegisterPushTokenUseCase(
        uow, plataformas=frozenset(PushPlatform), security_audit=auditoria, reloj=lambda: AHORA
    )


async def test_register_for_current_device_stores_it(uow, registrar):
    """
    Given: Una sesión desde un iPhone
    When: La app manda su token
    Then: Queda como el token de ESE dispositivo, con el entorno de producción
    """
    yo = UserId.generate()
    iphone = await _dispositivo(uow, yo, "Mozilla/5.0 (iPhone) Mobile Safari")

    respuesta = await registrar.execute(_guardar(yo, iphone))

    assert respuesta == RegisterPushTokenResponseDTO(device_id=str(iphone.id.value))
    guardado = await uow.push_tokens.find_by_device(iphone.id)
    assert guardado is not None
    assert guardado.value == TOKEN
    assert guardado.platform is PushPlatform.IOS
    assert guardado.apns_environment is ApnsEnvironment.PRODUCTION
    assert uow.push_tokens.updated_at[iphone.id] == AHORA


async def test_register_second_token_same_device_replaces_it(uow, registrar):
    """
    Given: Un dispositivo que ya tiene token
    When: Manda otro
    Then: Se queda solo con el nuevo
    """
    yo = UserId.generate()
    iphone = await _dispositivo(uow, yo, "Mozilla/5.0 (iPhone) Mobile Safari")
    await registrar.execute(_guardar(yo, iphone, TOKEN))

    await registrar.execute(_guardar(yo, iphone, OTRO_TOKEN))

    guardado = await uow.push_tokens.find_by_device(iphone.id)
    assert guardado is not None
    assert guardado.value == OTRO_TOKEN


async def test_register_same_token_from_other_account_moves_it(uow, registrar):
    """
    Given: Ana guardó el token de un teléfono
    When: En ese teléfono entra Luis y la app manda el mismo token
    Then: El token es de Luis y Ana ya no lo tiene (un aviso de Ana no le llega a él)
    """
    ana, luis = UserId.generate(), UserId.generate()
    de_ana = await _dispositivo(uow, ana, "Mozilla/5.0 (iPhone) Mobile Safari Ana")
    de_luis = await _dispositivo(uow, luis, "Mozilla/5.0 (iPhone) Mobile Safari Luis")
    await registrar.execute(_guardar(ana, de_ana))

    await registrar.execute(_guardar(luis, de_luis))

    assert await uow.push_tokens.find_by_device(de_ana.id) is None
    guardado = await uow.push_tokens.find_by_device(de_luis.id)
    assert guardado is not None
    assert guardado.value == TOKEN


async def test_register_for_device_of_other_user_is_rejected(uow, registrar):
    """
    Given: Un dispositivo que es de otra cuenta
    When: Se intenta guardar un token para él
    Then: PushDeviceNotFoundError y no se guarda nada
    """
    yo, otro = UserId.generate(), UserId.generate()
    ajeno = await _dispositivo(uow, otro, "Mozilla/5.0 (iPhone) Mobile Safari")

    with pytest.raises(PushDeviceNotFoundError):
        await registrar.execute(_guardar(yo, ajeno))

    assert await uow.push_tokens.find_by_device(ajeno.id) is None


async def test_register_for_revoked_device_is_rejected(uow, registrar):
    """
    Given: El dispositivo de la sesión, revocado mientras tanto
    When: Llega su token
    Then: PushDeviceNotFoundError: un dispositivo revocado no recibe avisos
    """
    yo = UserId.generate()
    iphone = await _dispositivo(uow, yo, "Mozilla/5.0 (iPhone) Mobile Safari")
    iphone.revoke()
    await uow.user_devices.save(iphone)

    with pytest.raises(PushDeviceNotFoundError):
        await registrar.execute(_guardar(yo, iphone))


async def test_register_with_invalid_token_is_rejected(uow, registrar):
    """
    Given: Un token de Android con entorno de APNs
    When: Llega
    Then: PushTokenInvalidoError y no se guarda
    """
    yo = UserId.generate()
    movil = await _dispositivo(uow, yo, "Mozilla/5.0 (Linux; Android 15) Mobile")

    with pytest.raises(PushTokenInvalidoError):
        await registrar.execute(
            _guardar(yo, movil, platform="ANDROID", apns_environment="production")
        )

    assert await uow.push_tokens.find_by_device(movil.id) is None


async def test_register_with_unreadable_device_id_is_rejected(uow, registrar):
    """
    Given: Un id de dispositivo que no es un UUID
    When: Llega un token
    Then: PushDeviceNotFoundError
    """
    yo = UserId.generate()
    with pytest.raises(PushDeviceNotFoundError):
        await registrar.execute(
            RegisterPushTokenRequestDTO(
                user_id=str(yo.value),
                device_id="no-es-un-id",
                access_issued_at=EMITIDO,
                platform="IOS",
                token=TOKEN,
            )
        )


async def test_delete_removes_current_device_token(uow, registrar):
    """
    Given: Un dispositivo con token
    When: Se quita
    Then: Ya no tiene token, y el de otro dispositivo de la cuenta sigue
    """
    yo = UserId.generate()
    iphone = await _dispositivo(uow, yo, "Mozilla/5.0 (iPhone) Mobile Safari")
    ipad = await _dispositivo(uow, yo, "Mozilla/5.0 (iPad) Mobile Safari")
    await registrar.execute(_guardar(yo, iphone, TOKEN))
    await registrar.execute(_guardar(yo, ipad, OTRO_TOKEN))

    respuesta = await DeletePushTokenUseCase(uow).execute(
        DeletePushTokenRequestDTO(user_id=str(yo.value), device_id=str(iphone.id.value))
    )

    assert respuesta == DeletePushTokenResponseDTO(removed=True)
    assert await uow.push_tokens.find_by_device(iphone.id) is None
    assert await uow.push_tokens.find_by_device(ipad.id) is not None


async def test_delete_without_token_does_nothing(uow):
    """
    Given: Un dispositivo sin token
    When: Se pide quitarlo
    Then: No falla
    """
    yo = UserId.generate()
    iphone = await _dispositivo(uow, yo, "Mozilla/5.0 (iPhone) Mobile Safari")

    respuesta = await DeletePushTokenUseCase(uow).execute(
        DeletePushTokenRequestDTO(user_id=str(yo.value), device_id=str(iphone.id.value))
    )

    assert respuesta == DeletePushTokenResponseDTO(removed=False)
    assert await uow.push_tokens.find_by_device(iphone.id) is None


async def test_delete_for_device_of_other_user_does_not_touch_it(uow, registrar):
    """
    Given: El token del dispositivo de otra cuenta
    When: Alguien pide quitar «el suyo» con ese id
    Then: El de la otra cuenta sigue
    """
    yo, otro = UserId.generate(), UserId.generate()
    ajeno = await _dispositivo(uow, otro, "Mozilla/5.0 (iPhone) Mobile Safari")
    await registrar.execute(_guardar(otro, ajeno))

    await DeletePushTokenUseCase(uow).execute(
        DeletePushTokenRequestDTO(user_id=str(yo.value), device_id=str(ajeno.id.value))
    )

    assert await uow.push_tokens.find_by_device(ajeno.id) is not None


async def test_register_locks_the_device_row(uow, registrar):
    """
    Given: Un iPhone de la sesión
    When: Guarda su token
    Then: Lee el dispositivo con su fila bloqueada, como el cierre de sesión: un cierre a
          la vez no deja un token colgando de una sesión ya cerrada
    """
    yo = UserId.generate()
    iphone = await _dispositivo(uow, yo, "Mozilla/5.0 (iPhone) Mobile Safari")
    bloqueadas = []
    original = uow.user_devices.find_by_id_for_update

    async def bloquea(device_id):
        bloqueadas.append(device_id)
        return await original(device_id)

    uow.user_devices.find_by_id_for_update = bloquea

    await registrar.execute(_guardar(yo, iphone))

    assert bloqueadas == [iphone.id]


@pytest.mark.parametrize(
    ("disponibles", "plataforma"),
    [({PushPlatform.ANDROID}, "IOS"), ({PushPlatform.IOS}, "ANDROID"), (set(), "IOS")],
)
async def test_register_for_platform_without_provider_is_rejected(uow, disponibles, plataforma):
    """
    Given: Solo configurado el proveedor de la otra plataforma (o ninguno)
    When: Llega un token de esta
    Then: PushPlatformUnavailableError y nada guardado: no habría por dónde mandarle nada
    """
    yo = UserId.generate()
    movil = await _dispositivo(uow, yo, "Mozilla/5.0 (iPhone) Mobile Safari")
    registrar = RegisterPushTokenUseCase(
        uow, plataformas=frozenset(disponibles), security_audit=Mock()
    )

    with pytest.raises(PushPlatformUnavailableError):
        await registrar.execute(_guardar(yo, movil, platform=plataforma))

    assert await uow.push_tokens.find_by_device(movil.id) is None


async def test_register_after_sessions_closed_on_the_device_is_rejected(uow, registrar):
    """
    Given: Un iPhone cuyas sesiones se cerraron (cierre de sesión o cambio de contraseña)
           DESPUÉS de emitirse el acceso de esta petición: una petición que llega en
           carrera con el cierre
    When: Llega su token
    Then: PushDeviceNotFoundError y nada guardado: no vuelve a poner el token que el
          cierre quitó
    """
    yo = UserId.generate()
    iphone = await _dispositivo(uow, yo, "Mozilla/5.0 (iPhone) Mobile Safari")
    iphone.cierra_las_sesiones(datetime.now(UTC))
    await uow.user_devices.save(iphone)

    with pytest.raises(PushDeviceNotFoundError):
        await registrar.execute(
            _guardar(yo, iphone, access_issued_at=EMITIDO - timedelta(minutes=1).total_seconds())
        )

    assert await uow.push_tokens.find_by_device(iphone.id) is None


async def test_register_with_access_issued_after_closing_is_accepted(uow, registrar):
    """
    Given: Un iPhone con las sesiones cerradas hace una hora y un acceso nuevo
    When: Llega su token
    Then: Se guarda
    """
    yo = UserId.generate()
    iphone = await _dispositivo(uow, yo, "Mozilla/5.0 (iPhone) Mobile Safari")
    iphone.cierra_las_sesiones(datetime.now(UTC) - timedelta(hours=1))
    await uow.user_devices.save(iphone)

    await registrar.execute(_guardar(yo, iphone))

    assert await uow.push_tokens.find_by_device(iphone.id) is not None


async def test_register_token_moved_from_other_account_is_logged(uow, registrar, auditoria):
    """
    Given: El token guardado para el teléfono de Ana
    When: Llega el mismo desde la sesión de Luis
    Then: Queda en el log de seguridad que pasó de Ana a Luis, sin el token
    """
    ana, luis = UserId.generate(), UserId.generate()
    de_ana = await _dispositivo(uow, ana, "Mozilla/5.0 (iPhone) Mobile Safari Ana")
    de_luis = await _dispositivo(uow, luis, "Mozilla/5.0 (iPhone) Mobile Safari Luis")
    await registrar.execute(_guardar(ana, de_ana))

    await registrar.execute(_guardar(luis, de_luis))

    auditoria.log_push_token_moved.assert_called_once()
    llamada = auditoria.log_push_token_moved.call_args.kwargs
    assert (llamada["user_id"], llamada["previous_user_id"]) == (
        str(luis.value),
        str(ana.value),
    )
    assert TOKEN not in str(auditoria.mock_calls)


async def test_register_token_moved_between_own_devices_is_not_logged(uow, registrar, auditoria):
    """
    Given: El token en el iPhone de Ana
    When: Llega desde otro dispositivo de Ana
    Then: Se mueve sin nada en el log de seguridad: es de la misma cuenta
    """
    ana = UserId.generate()
    iphone = await _dispositivo(uow, ana, "Mozilla/5.0 (iPhone) Mobile Safari")
    ipad = await _dispositivo(uow, ana, "Mozilla/5.0 (iPad) Mobile Safari")
    await registrar.execute(_guardar(ana, iphone))

    await registrar.execute(_guardar(ana, ipad))

    auditoria.log_push_token_moved.assert_not_called()
