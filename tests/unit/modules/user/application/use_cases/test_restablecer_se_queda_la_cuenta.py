"""
Restablecer la contraseña de una cuenta SIN verificar se la queda, como Google (#749).

El enlace llega al buzón del correo de la cuenta: quien lo usa demuestra que el
correo es suyo. Lo que dejó quien creó la cuenta o le cambió el correo (un Google
vinculado, sus dispositivos, sus sesiones) no se probó y se quita.

  #   Caso                                         | Resultado
  ----|--------------------------------------------|---------------------------------------
  R1  sin verificar, con un Google ajeno, sesiones | verificada, la contraseña nueva, sin ese
                                                   |   Google, dispositivos y sesiones fuera
  R2  ya verificada, con un Google                | sin ese Google (BE #753); sesiones y
                                                   |   dispositivos, fuera (tabla de caminos)
  R3  la toma                                      | al log de seguridad, con lo que se cerró;
                                                   |   un log roto no cambia el restablecimiento
  R6  la toma (BE #753, punto 6)                   | en vez de «contraseña cambiada», el aviso
                                                   |   de cuenta asegurada, «por restablecimiento»
  R6b ya verificada                                | «contraseña cambiada», como hoy
  R6c el aviso falla                               | el restablecimiento se queda
"""

from unittest.mock import AsyncMock

import pytest

from src.config.rechazos_del_enlace_de_recuperacion import RechazosDelEnlaceEnMemoria
from src.modules.user.application.dto.user_dto import ResetPasswordRequestDTO
from src.modules.user.application.use_cases.reset_password_use_case import (
    ResetPasswordUseCase,
)
from src.modules.user.domain.entities.refresh_token import RefreshToken
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_device import UserDevice
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.device_fingerprint import DeviceFingerprint
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.infrastructure.security.security_audit_logger import SecurityAuditLogger
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

pytestmark = pytest.mark.asyncio

NUEVA = "OtraClave#2026segura"


async def _escena(verificada: bool, con_google: bool = True):
    uow = InMemoryUnitOfWork()
    cuenta = User.create(
        first_name="Ana",
        last_name="Dueña",
        email_str="ana@example.com",
        plain_password="Vieja#2026clave",
    )
    if verificada:
        cuenta.confirm_email_ownership()
    token = cuenta.generate_password_reset_token()
    dispositivo = UserDevice.create(
        user_id=cuenta.id,
        fingerprint=DeviceFingerprint.create(
            "Mozilla/5.0 (X11; Linux x86_64) Firefox/131.0", "198.51.100.9"
        ),
    )
    async with uow:
        await uow.users.save(cuenta)
        await uow.user_devices.save(dispositivo)
        await uow.refresh_tokens.save(
            RefreshToken.create(
                user_id=cuenta.id,
                token="sesion-de-antes",
                device_id=dispositivo.id,
                expires_in_days=7,
            )
        )
        if con_google:
            await uow.oauth_accounts.save(
                UserOAuthAccount.create(
                    user_id=cuenta.id,
                    provider=OAuthProvider.GOOGLE,
                    provider_user_id="google-de-otro",
                    provider_email="otro@example.com",
                )
            )
    return (
        uow,
        cuenta,
        dispositivo,
        ResetPasswordUseCase(
            uow,
            AsyncMock(),
            security_audit=SecurityAuditLogger(),
            rechazos=RechazosDelEnlaceEnMemoria(),
        ),
        token,
    )


async def _restablece(caso, token):
    return await caso.execute(
        ResetPasswordRequestDTO(
            token=token, new_password=NUEVA, ip_address="203.0.113.7", user_agent="Navegador"
        )
    )


async def test_r1_an_unverified_account_is_claimed_by_whoever_resets_it():
    """
    Given: Una cuenta sin verificar, con un Google vinculado, un dispositivo y una sesión
    When: Se restablece la contraseña con el enlace del correo
    Then: Verificada, con la contraseña nueva, sin ese Google, el dispositivo revocado y la
          sesión revocada
    """
    uow, cuenta, dispositivo, caso, token = await _escena(verificada=False)

    await _restablece(caso, token)

    async with uow:
        guardada = await uow.users.find_by_id(cuenta.id)
        assert guardada.email_verified
        assert guardada.verify_password(NUEVA)
        assert (
            await uow.oauth_accounts.find_by_user_id_and_provider(cuenta.id, OAuthProvider.GOOGLE)
            is None
        )
        assert not (await uow.user_devices.find_by_id(dispositivo.id)).is_active
        assert (await uow.refresh_tokens.find_by_token_hash("sesion-de-antes")).revoked


async def test_r2_a_verified_account_also_loses_its_google():
    """
    Given: Una cuenta verificada, con un Google y un dispositivo
    When: Se restablece la contraseña
    Then: Sin ese Google (pudo vincularlo quien entró en la cuenta: BE #753, Agustín);
          sesiones y dispositivos, revocados. Quien lo tenga de verdad lo vuelve a vincular
    """
    uow, cuenta, dispositivo, caso, token = await _escena(verificada=True)

    await _restablece(caso, token)

    async with uow:
        assert (
            await uow.oauth_accounts.find_by_user_id_and_provider(cuenta.id, OAuthProvider.GOOGLE)
            is None
        )
        assert not (await uow.user_devices.find_by_id(dispositivo.id)).is_active
        assert (await uow.refresh_tokens.find_by_token_hash("sesion-de-antes")).revoked


async def test_r3_the_claim_goes_to_the_security_log(monkeypatch):
    """La toma por restablecimiento, al log, con lo que se cerró y por dónde."""
    from src.shared.infrastructure.logging import security_logger as modulo

    apuntes = []
    monkeypatch.setattr(
        modulo.SecurityLogger,
        "log_unverified_account_claimed",
        lambda self, **kw: apuntes.append(kw),
    )
    _uow, cuenta, _d, caso, token = await _escena(verificada=False)

    await _restablece(caso, token)

    assert apuntes == [
        {
            "user_id": str(cuenta.id.value),
            "devices_revoked": 1,
            "tokens_revoked": 1,
            "via": "password_reset",
            "links_removed": 1,
            "ip_address": "203.0.113.7",
            "user_agent": "Navegador",
        }
    ]


async def test_r3_a_broken_log_does_not_undo_the_reset(monkeypatch):
    """Si el log falla, la contraseña queda cambiada y la cuenta tomada igual."""
    from src.shared.infrastructure.logging import security_logger as modulo

    def roto(self, **kw):
        raise RuntimeError("disco lleno")

    monkeypatch.setattr(modulo.SecurityLogger, "log_unverified_account_claimed", roto)
    uow, cuenta, _d, caso, token = await _escena(verificada=False)

    await _restablece(caso, token)

    async with uow:
        assert (await uow.users.find_by_id(cuenta.id)).verify_password(NUEVA)


async def test_r4_a_claim_right_before_the_lock_wins_over_the_reset():
    """
    Given: Una cuenta sin verificar con su enlace de restablecer
    When: Justo antes de que el restablecimiento bloquee la fila, Google se la queda
          (borra el token)
    Then: El enlace ya no vale (token inválido) y lo de Google se queda: el
          restablecimiento no le quita el Google recién vinculado
    """
    import copy

    from src.modules.user.domain.exceptions.invalid_reset_token_error import InvalidResetTokenError

    uow, cuenta, _d, caso, token = await _escena(verificada=False)

    async def tomada(user_id):
        # La toma de Google, a la vez: se queda la cuenta y vincula SU Google
        otra = copy.deepcopy(uow.users._users[user_id])
        otra.claim_with_verified_oauth(language=None)
        uow.users._users[user_id] = otra
        anterior = await uow.oauth_accounts.find_by_user_id_and_provider(
            user_id, OAuthProvider.GOOGLE
        )
        await uow.oauth_accounts.delete(anterior)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(
                user_id=user_id,
                provider=OAuthProvider.GOOGLE,
                provider_user_id="google-del-dueno",
                provider_email="ana@example.com",
            )
        )
        return otra

    uow.users.find_by_id_for_update = tomada

    with pytest.raises(InvalidResetTokenError):
        await _restablece(caso, token)

    async with uow:
        suyo = await uow.oauth_accounts.find_by_user_id_and_provider(
            cuenta.id, OAuthProvider.GOOGLE
        )
        assert suyo.provider_user_id == "google-del-dueno"


async def test_r5_any_reset_cancels_a_pending_email_change():
    """
    Given: Una cuenta verificada con un cambio de correo pendiente
    When: Restablece la contraseña (quizá porque alguien entró en ella)
    Then: El pendiente se anula: quien lo pidiera ya no se la lleva
    """

    uow, cuenta, _d, caso, token = await _escena(verificada=True)
    cuenta.request_email_change("otro@example.com", ahora=ahora_utc_sin_zona())
    async with uow:
        await uow.users.save(cuenta)

    await _restablece(caso, token)

    async with uow:
        assert (await uow.users.find_by_id(cuenta.id)).pending_email_token is None


async def test_r6_a_claim_sends_the_secured_notice_instead():
    """
    Given: Una cuenta sin verificar
    When: Se restablece la contraseña con el enlace
    Then: El aviso de cuenta asegurada, por restablecimiento, y no el de contraseña cambiada
    """
    _uow, _cuenta, _d, caso, token = await _escena(verificada=False)

    await _restablece(caso, token)

    caso._email_service.send_account_secured_notice.assert_awaited_once_with(
        to_email="ana@example.com", user_name="Ana", via="reset"
    )
    caso._email_service.send_password_changed_notification.assert_not_awaited()


async def test_r6b_a_verified_account_gets_the_usual_notice():
    """Sin toma, el aviso de siempre."""
    _uow, _cuenta, _d, caso, token = await _escena(verificada=True)

    await _restablece(caso, token)

    caso._email_service.send_account_secured_notice.assert_not_awaited()
    caso._email_service.send_password_changed_notification.assert_awaited_once()


async def test_r6c_a_failing_notice_keeps_the_reset():
    """El aviso no deshace el restablecimiento, ya guardado."""
    uow, cuenta, _d, caso, token = await _escena(verificada=False)
    caso._email_service.send_account_secured_notice.side_effect = RuntimeError("smtp")

    await _restablece(caso, token)

    async with uow:
        assert (await uow.users.find_by_id(cuenta.id)).verify_password(NUEVA)


# Restablecer la contraseña de una cuenta VERIFICADA quita su Google y no quedaba en el
# log de seguridad (Agustín, 8 nov 2026: corrige el G4 de la tabla). Sin verificar ya
# queda en la toma, con su `links_removed`: ahí no se apunta otra vez
def _mira_desvinculos(monkeypatch) -> list:
    """Sustituye el log de Google desvinculado por una lista que lo apunta."""
    from src.shared.infrastructure.logging import security_logger as modulo

    apuntes: list = []
    monkeypatch.setattr(
        modulo.SecurityLogger,
        "log_google_account_unlinked",
        lambda self, **kw: apuntes.append(kw),
    )
    return apuntes


async def test_reset_verified_with_google_logs_the_google_unlink(monkeypatch):
    """
    Given: Una cuenta verificada con un Google vinculado
    When: Se restablece la contraseña
    Then: El log apunta el Google quitado, por el restablecimiento, con la red
    """
    apuntes = _mira_desvinculos(monkeypatch)
    _uow, cuenta, _d, caso, token = await _escena(verificada=True)

    await _restablece(caso, token)

    assert apuntes == [
        {
            "user_id": str(cuenta.id.value),
            "via": "password_reset",
            "ip_address": "203.0.113.7",
            "user_agent": "Navegador",
        }
    ]


async def test_reset_verified_without_google_logs_no_google_unlink(monkeypatch):
    """
    Given: Una cuenta verificada sin Google
    When: Se restablece la contraseña
    Then: Ningún «Google desvinculado» en el log
    """
    apuntes = _mira_desvinculos(monkeypatch)
    _uow, _c, _d, caso, token = await _escena(verificada=True, con_google=False)

    await _restablece(caso, token)

    assert apuntes == []


async def test_reset_unverified_claim_logs_no_separate_google_unlink(monkeypatch):
    """
    Given: Una cuenta sin verificar con un Google ajeno
    When: Se restablece la contraseña (se la queda)
    Then: El Google quitado va solo en la línea de la toma, no en otra
    """
    apuntes = _mira_desvinculos(monkeypatch)
    _uow, _c, _d, caso, token = await _escena(verificada=False)

    await _restablece(caso, token)

    assert apuntes == []


async def test_reset_verified_with_broken_google_log_still_resets(monkeypatch):
    """
    Given: Una cuenta verificada con Google y un log que falla
    When: Se restablece la contraseña
    Then: La contraseña cambia y el Google se quita igual
    """
    from src.shared.infrastructure.logging import security_logger as modulo

    def roto(self, **kw):
        raise RuntimeError("disco lleno")

    monkeypatch.setattr(modulo.SecurityLogger, "log_google_account_unlinked", roto)
    uow, cuenta, _d, caso, token = await _escena(verificada=True)

    await _restablece(caso, token)

    async with uow:
        assert (await uow.users.find_by_id(cuenta.id)).verify_password(NUEVA)
        assert (
            await uow.oauth_accounts.find_by_user_id_and_provider(cuenta.id, OAuthProvider.GOOGLE)
            is None
        )


# Y el dueño se entera en el correo de contraseña cambiada, con una frase (Agustín, 8 nov
# 2026): el aviso aparte de «Google desvinculado» decía «¿No has sido tú? Cambia tu
# contraseña» y, recién restablecida, parecía una alerta de intrusión


async def test_reset_verified_with_google_says_it_in_the_password_changed_email():
    """
    Given: Una cuenta verificada con un Google vinculado
    When: Se restablece la contraseña
    Then: El correo de contraseña cambiada lo dice, y no sale el aviso aparte de Google
    """
    _uow, cuenta, _d, caso, token = await _escena(verificada=True)

    await _restablece(caso, token)

    caso._email_service.send_password_changed_notification.assert_awaited_once_with(
        to_email=str(cuenta.email.value),
        user_name=cuenta.get_full_name(),
        providers_unlinked=("Google",),
    )
    caso._email_service.send_google_account_notice.assert_not_awaited()


async def test_reset_verified_without_google_does_not_mention_google():
    """
    Given: Una cuenta verificada sin Google
    When: Se restablece la contraseña
    Then: El correo de contraseña cambiada, sin la frase de Google
    """
    _uow, cuenta, _d, caso, token = await _escena(verificada=True, con_google=False)

    await _restablece(caso, token)

    caso._email_service.send_password_changed_notification.assert_awaited_once_with(
        to_email=str(cuenta.email.value), user_name=cuenta.get_full_name(), providers_unlinked=()
    )
    caso._email_service.send_google_account_notice.assert_not_awaited()


async def test_reset_unverified_claim_sends_no_separate_google_notice():
    """
    Given: Una cuenta sin verificar con un Google ajeno
    When: Se restablece la contraseña (se la queda)
    Then: Solo el aviso de cuenta asegurada: ni el de contraseña ni otro de Google
    """
    _uow, _c, _d, caso, token = await _escena(verificada=False)

    await _restablece(caso, token)

    caso._email_service.send_google_account_notice.assert_not_awaited()
    caso._email_service.send_password_changed_notification.assert_not_awaited()


async def test_reset_with_a_failing_password_email_still_succeeds_and_is_logged(monkeypatch):
    """
    Given: Una cuenta verificada y el correo de contraseña cambiada que falla
    When: Se restablece la contraseña
    Then: La respuesta es de éxito, la contraseña queda cambiada y el restablecimiento
          llega al log de seguridad (antes, el fallo del correo cortaba todo con un 500)
    """
    from src.shared.infrastructure.logging import security_logger as modulo

    apuntes = []
    monkeypatch.setattr(
        modulo.SecurityLogger,
        "log_password_reset_completed",
        lambda self, **kw: apuntes.append(kw),
    )
    uow, cuenta, _d, caso, token = await _escena(verificada=True)
    caso._email_service.send_password_changed_notification.side_effect = RuntimeError("smtp")

    respuesta = await _restablece(caso, token)

    assert respuesta.email == str(cuenta.email.value)
    async with uow:
        assert (await uow.users.find_by_id(cuenta.id)).verify_password(NUEVA)
    assert [a["success"] for a in apuntes] == [True]
