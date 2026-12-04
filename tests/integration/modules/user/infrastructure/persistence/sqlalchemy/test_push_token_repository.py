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
| T9   | un token de 1024 caracteres                        | cabe en el índice único       |
| T10  | el mismo token a la vez desde dos dispositivos     | en fila, sin 500: el segundo  |
"""

import asyncio
import secrets
import string
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.push_token import (
    MAX_LONGITUD_DEL_TOKEN,
    ApnsEnvironment,
    PushToken,
)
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

    de_quien = await repo.save_for_device(
        iphone.id, PushToken.crear("IOS", OTRO, None), AHORA + timedelta(hours=1)
    )
    assert de_quien == []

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
    # El de Luis primero: de quién era lo dice el dispositivo del token, no el orden
    de_luis = await _dispositivo(db_session, luis, "iPhone L")
    de_ana = await _dispositivo(db_session, ana, "iPhone A")
    await repo.save_for_device(de_ana.id, PushToken.crear("IOS", TOKEN, None), AHORA)

    de_quien = await repo.save_for_device(de_luis.id, PushToken.crear("IOS", TOKEN, None), AHORA)

    assert de_quien == [ana.id]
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


async def test_t9_token_at_the_limit_fits_the_unique_index(db_session):
    """T9. Given un token de 1024 caracteres / When se guarda / Then cabe en el índice único
    (con 4096 Postgres daba «index row size exceeds maximum»)."""
    repo = SQLAlchemyPushTokenRepository(db_session)
    ana = await _cuenta(db_session, "t9@example.com")
    movil = await _dispositivo(db_session, ana, "Pixel")
    # Al azar: uno repetido se comprime en el índice y cabría aunque fuera más largo
    alfabeto = string.ascii_letters + string.digits + ":_-."
    largo = "".join(secrets.choice(alfabeto) for _ in range(MAX_LONGITUD_DEL_TOKEN))

    await repo.save_for_device(movil.id, PushToken.crear("ANDROID", largo, None), AHORA)
    await db_session.flush()

    assert (await repo.find_by_device(movil.id)).value == largo


async def test_t10_same_token_saved_at_once_from_two_devices_never_fails(db_session):
    """
    T10. Given el mismo token guardándose a la vez desde dos dispositivos (dos
         transacciones sin confirmar)
    When: Confirma la primera y después la segunda
    Then: La segunda espera a la primera, no choca con el índice único, y el token queda
          en su dispositivo: una fila
    """
    ana = await _cuenta(db_session, "t10a@example.com")
    luis = await _cuenta(db_session, "t10l@example.com")
    de_ana = await _dispositivo(db_session, ana, "iPhone A")
    de_luis = await _dispositivo(db_session, luis, "iPhone L")
    await db_session.commit()
    token = PushToken.crear("IOS", TOKEN, None)

    async with AsyncSession(db_session.bind) as primera, AsyncSession(db_session.bind) as segunda:
        await SQLAlchemyPushTokenRepository(primera).save_for_device(de_ana.id, token, AHORA)
        en_espera = asyncio.create_task(
            SQLAlchemyPushTokenRepository(segunda).save_for_device(de_luis.id, token, AHORA)
        )
        await asyncio.sleep(0.5)
        assert not en_espera.done(), "la segunda tenía que esperar a la primera"
        await primera.commit()
        await en_espera
        await segunda.commit()

    assert await _filas(db_session) == 1
    assert (await SQLAlchemyPushTokenRepository(db_session).find_by_device(de_luis.id)) is not None


async def test_t11_only_tokens_of_revoked_devices_are_removed(db_session):
    """
    T11. Given tres dispositivos con token: uno usado hace una hora, uno sin usar desde
         hace 25 h y uno revocado
    When: Se quitan los de dispositivos revocados
    Then: Solo pierde el suyo el revocado: el inactivo sigue recibiendo avisos
    """
    repo = SQLAlchemyPushTokenRepository(db_session)
    ana = await _cuenta(db_session, "t11@example.com")
    ahora = datetime.now()  # noqa: DTZ005 - UTC sin zona como `last_used_at`
    dispositivos = []
    for i, (nombre, horas, revocado) in enumerate(
        (("iPhone", 1, False), ("iPad", 25, False), ("Mac", 1, True))
    ):
        device = await _dispositivo(db_session, ana, nombre)
        await db_session.execute(
            text("UPDATE user_devices SET last_used_at = :u, is_active = :a WHERE id = :id"),
            {"u": ahora - timedelta(hours=horas), "a": not revocado, "id": str(device.id.value)},
        )
        await repo.save_for_device(device.id, PushToken.crear("IOS", f"{i:02d}" * 32, None), AHORA)
        dispositivos.append(device)

    quitados = await repo.delete_for_revoked_devices()

    assert quitados == 1
    assert [await repo.find_by_device(d.id) is not None for d in dispositivos] == [
        True,
        True,
        False,
    ]


async def test_t12_save_takes_the_prefixed_64_bit_lock_with_a_timeout(db_session):
    """
    T12. Given un guardado sin confirmar
    When: Otra conexión intenta el candado del token con la convención del repositorio
          (`hashtextextended('push-token:<token>', 0)`)
    Then: Está cogido (no el de 32 bits sin prefijo), y la transacción espera 5 s como mucho
    """
    ana = await _cuenta(db_session, "t12@example.com")
    movil = await _dispositivo(db_session, ana, "Pixel")
    await db_session.commit()

    async with AsyncSession(db_session.bind) as guarda, AsyncSession(db_session.bind) as otra:
        await SQLAlchemyPushTokenRepository(guarda).save_for_device(
            movil.id, PushToken.crear("ANDROID", TOKEN, None), AHORA
        )
        tope = (await guarda.execute(text("SHOW lock_timeout"))).scalar_one()
        libre_el_nuevo = (
            await otra.execute(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": f"push-token:{TOKEN}"},
            )
        ).scalar_one()
        libre_el_viejo = (
            await otra.execute(text("SELECT pg_try_advisory_xact_lock(hashtext(:t))"), {"t": TOKEN})
        ).scalar_one()
        await guarda.rollback()
        await otra.rollback()

    assert tope == "5s"
    assert libre_el_nuevo is False
    assert libre_el_viejo is True


async def test_t8b_ios_row_without_apns_environment_is_rejected_by_the_database(db_session):
    """T8b. Given un dispositivo / When se escribe a mano iOS sin entorno de APNs / Then la
    restricción lo rechaza (un NULL dejaba pasar la comprobación)."""
    ana = await _cuenta(db_session, "t8b@example.com")
    iphone = await _dispositivo(db_session, ana, "iPhone")

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "insert into push_tokens (device_id, platform, token, apns_environment,"
                " created_at, updated_at) values (:d, 'IOS', 'x', NULL, now(), now())"
            ),
            {"d": str(iphone.id.value)},
        )
