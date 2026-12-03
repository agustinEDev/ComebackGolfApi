"""
Los tokens de avisos contra PostgreSQL (ADR-063).

| Caso | Situación                                          | Resultado                     |
|------|----------------------------------------------------|-------------------------------|
| T1   | guardar en un dispositivo                          | queda, con su entorno         |
| T2   | otro token en el mismo dispositivo                 | sustituye, una fila           |
| T3   | el mismo token en un dispositivo de otra cuenta    | se mueve: una fila, la nueva  |
| T4   | quitar el de un dispositivo                        | el otro sigue                 |
| T5   | quitar todos los de una cuenta                     | los de otra cuenta siguen     |
| T6   | borrar la cuenta (los datos personales)            | sus tokens caen en cascada    |
| T7   | purgar los dispositivos que no se usan             | sus tokens caen en cascada    |
| T8   | una fila de Android con entorno de APNs            | la base de datos la rechaza   |
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.push_token import ApnsEnvironment, PushToken
from src.modules.user.infrastructure.persistence.sqlalchemy.datos_personales_de_usuario import (
    SQLAlchemyDatosPersonalesDeUsuario,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.push_token_repository import (
    SQLAlchemyPushTokenRepository,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_device_repository import (
    SQLAlchemyUserDeviceRepository,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.user_repository import (
    SQLAlchemyUserRepository,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

AHORA = datetime(2026, 12, 3, 10, 0)
TOKEN = "ab" * 32
OTRO = "cd" * 32


async def _cuenta(db_session, email: str) -> User:
    user = User.create(
        first_name="Ana", last_name="Lopez", email_str=email, plain_password="ValidPassword123!"
    )
    await SQLAlchemyUserRepository(db_session).save(user)
    await db_session.flush()
    return user


async def _dispositivo(db_session, user: User, nombre: str) -> UserDevice:
    device = UserDevice.create(
        user.id, DeviceFingerprint.create(f"Mozilla/5.0 ({nombre}) Mobile Safari", "1.2.3.4")
    )
    await SQLAlchemyUserDeviceRepository(db_session).save(device)
    await db_session.flush()
    return device


async def _filas(db_session) -> int:
    return (await db_session.execute(text("select count(*) from push_tokens"))).scalar_one()


async def test_t1_save_stores_token_with_environment(db_session):
    """T1. Given un iPhone / When se guarda su token de pruebas / Then queda tal cual."""
    repo = SQLAlchemyPushTokenRepository(db_session)
    ana = await _cuenta(db_session, "t1@example.com")
    iphone = await _dispositivo(db_session, ana, "iPhone")

    await repo.save_for_device(iphone.id, PushToken.crear("IOS", TOKEN, "sandbox"), AHORA)

    guardado = await repo.find_by_device(iphone.id)
    assert guardado == PushToken.crear("IOS", TOKEN, "sandbox")
    assert guardado.apns_environment is ApnsEnvironment.SANDBOX


async def test_t2_second_token_same_device_replaces_it(db_session):
    """T2. Given un iPhone con token / When manda otro / Then una sola fila, la nueva."""
    repo = SQLAlchemyPushTokenRepository(db_session)
    ana = await _cuenta(db_session, "t2@example.com")
    iphone = await _dispositivo(db_session, ana, "iPhone")
    await repo.save_for_device(iphone.id, PushToken.crear("IOS", TOKEN, None), AHORA)

    await repo.save_for_device(
        iphone.id, PushToken.crear("IOS", OTRO, None), AHORA + timedelta(hours=1)
    )

    assert await _filas(db_session) == 1
    assert (await repo.find_by_device(iphone.id)).value == OTRO
    actualizado = (
        await db_session.execute(text("select updated_at, created_at from push_tokens"))
    ).one()
    assert actualizado.updated_at == AHORA + timedelta(hours=1)
    assert actualizado.created_at == AHORA


async def test_t3_same_token_other_account_moves_it(db_session):
    """T3. Given el token en el móvil de Ana / When llega desde la sesión de Luis / Then
    es solo de Luis."""
    repo = SQLAlchemyPushTokenRepository(db_session)
    ana = await _cuenta(db_session, "t3a@example.com")
    luis = await _cuenta(db_session, "t3l@example.com")
    de_ana = await _dispositivo(db_session, ana, "iPhone A")
    de_luis = await _dispositivo(db_session, luis, "iPhone L")
    await repo.save_for_device(de_ana.id, PushToken.crear("IOS", TOKEN, None), AHORA)

    await repo.save_for_device(de_luis.id, PushToken.crear("IOS", TOKEN, None), AHORA)

    assert await _filas(db_session) == 1
    assert await repo.find_by_device(de_ana.id) is None
    assert (await repo.find_by_device(de_luis.id)).value == TOKEN


async def test_t4_delete_for_device_keeps_the_other(db_session):
    """T4. Given un iPhone y un iPad con token / When se quita el del iPhone / Then el iPad sigue."""
    repo = SQLAlchemyPushTokenRepository(db_session)
    ana = await _cuenta(db_session, "t4@example.com")
    iphone = await _dispositivo(db_session, ana, "iPhone")
    ipad = await _dispositivo(db_session, ana, "iPad")
    await repo.save_for_device(iphone.id, PushToken.crear("IOS", TOKEN, None), AHORA)
    await repo.save_for_device(ipad.id, PushToken.crear("IOS", OTRO, None), AHORA)

    assert await repo.delete_for_device(iphone.id) == 1
    assert await repo.delete_for_device(iphone.id) == 0

    assert await repo.find_by_device(iphone.id) is None
    assert await repo.find_by_device(ipad.id) is not None


async def test_t5_delete_all_for_user_keeps_other_accounts(db_session):
    """T5. Given dos tokens de Ana y uno de Luis / When se quitan los de Ana / Then el de
    Luis sigue."""
    repo = SQLAlchemyPushTokenRepository(db_session)
    ana = await _cuenta(db_session, "t5a@example.com")
    luis = await _cuenta(db_session, "t5l@example.com")
    for i, (user, nombre) in enumerate(((ana, "iPhone"), (ana, "iPad"), (luis, "Pixel"))):
        device = await _dispositivo(db_session, user, nombre)
        await repo.save_for_device(device.id, PushToken.crear("ANDROID", f"tok{i}", None), AHORA)

    assert await repo.delete_all_for_user(ana.id) == 2

    assert await _filas(db_session) == 1


async def test_t6_deleting_the_account_data_cascades_to_tokens(db_session):
    """T6. Given Ana con token / When se borran sus datos personales (borrar la cuenta) /
    Then su token cae con sus dispositivos."""
    repo = SQLAlchemyPushTokenRepository(db_session)
    ana = await _cuenta(db_session, "t6@example.com")
    iphone = await _dispositivo(db_session, ana, "iPhone")
    await repo.save_for_device(iphone.id, PushToken.crear("IOS", TOKEN, None), AHORA)

    await SQLAlchemyDatosPersonalesDeUsuario(db_session).borra_los_de(ana.id)

    assert await _filas(db_session) == 0


async def test_t7_purging_stale_devices_cascades_to_tokens(db_session):
    """T7. Given un dispositivo sin usar con token / When se purgan los viejos / Then su
    token cae con él."""
    repo = SQLAlchemyPushTokenRepository(db_session)
    ana = await _cuenta(db_session, "t7@example.com")
    viejo = await _dispositivo(db_session, ana, "iPhone")
    await repo.save_for_device(viejo.id, PushToken.crear("IOS", TOKEN, None), AHORA)

    await SQLAlchemyUserDeviceRepository(db_session).delete_unused_since(
        datetime.now() + timedelta(days=1)  # noqa: DTZ005 - el corte, por delante de todo
    )

    assert await _filas(db_session) == 0


async def test_t8_android_row_with_apns_environment_is_rejected_by_the_database(db_session):
    """T8. Given un dispositivo / When se escribe a mano Android con entorno / Then la
    restricción lo rechaza."""
    ana = await _cuenta(db_session, "t8@example.com")
    movil = await _dispositivo(db_session, ana, "Pixel")

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "insert into push_tokens (device_id, platform, token, apns_environment,"
                " created_at, updated_at) values (:d, 'ANDROID', 'x', 'production', now(), now())"
            ),
            {"d": str(movil.id.value)},
        )
