"""
Atender los avisos de servidor a servidor de Apple (ADR-062, decisiones del 3 dic 2026).

| Caso | Aviso                              | Vínculo                    | Resultado                    |
|------|------------------------------------|----------------------------|------------------------------|
| N1   | consent-revoked                    | Apple con token, sesiones  | unlinked: sin vínculo, sin   |
|      |                                    |                            | sesiones, token revocado,    |
|      |                                    |                            | cuenta intacta, al log       |
| N2   | account-delete, Apple único acceso | solo Apple                 | unlinked; la cuenta sigue    |
| N3   | el mismo aviso dos veces           | -                          | unlinked y luego ignored     |
| N4   | consent-revoked                    | sub sin vínculo            | ignored, nada cambia         |
| N5   | consent-revoked anterior al vínculo| vínculo rehecho después    | ignored, el vínculo sigue    |
| N6   | Apple falla al revocar             | -                          | unlinked; el token en la cola|
| N7   | email-disabled                     | Apple                      | recorded: desde cuándo       |
| N8   | email-disabled dos veces           | -                          | igual que una                |
| N9   | email-enabled                      | desactivado                | recorded: activo             |
| N10  | email-disabled                     | sub sin vínculo            | ignored                      |
| N11  | tipo desconocido                   | Apple                      | ignored, nada cambia         |
| N12  | aviso inválido                     | -                          | AvisoDeAppleInvalidoError    |
| N13  | consent-revoked                    | otra cuenta con Google     | solo se toca la del sub      |
| L1   | el log no lleva el sub             |                            |                              |
"""

import logging
from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from src.modules.user.application.dto.apple_dto import HandleAppleNotificationRequestDTO
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
)
from src.modules.user.application.ports.notificaciones_de_apple_port import (
    AvisoDeApple,
    AvisoDeAppleInvalidoError,
    ILectorDeAvisosDeApple,
    TipoDeAvisoDeApple,
)
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.use_cases.handle_apple_notification_use_case import (
    HandleAppleNotificationUseCase,
)
from src.modules.user.domain.entities.refresh_token import RefreshToken
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.unit.modules.user.apple_de_prueba import SERVICES_ID, AppleFalso, cifrado, cuenta

pytestmark = pytest.mark.asyncio

SUB = "apple-sub-1"
AHORA = ahora_utc_sin_zona()


class _Lector(ILectorDeAvisosDeApple):
    """Devuelve el aviso que se le diga, o lo rechaza."""

    def __init__(self, aviso: AvisoDeApple | None):
        self.aviso = aviso

    async def lee(self, payload: str) -> AvisoDeApple:
        if self.aviso is None:
            raise AvisoDeAppleInvalidoError("Invalid Apple notification")
        return self.aviso


def _aviso(tipo, *, sub=SUB, ocurrio=AHORA) -> AvisoDeApple:
    return AvisoDeApple(tipo=tipo, subject=sub, ocurrio=ocurrio)


def _caso(uow, aviso, *, apple=None, audit=None) -> HandleAppleNotificationUseCase:
    return HandleAppleNotificationUseCase(
        uow,
        _Lector(aviso),
        IntentaLasRevocaciones(uow, apple or AppleFalso(), cifrado()),
        security_audit=audit or MagicMock(),
    )


def _peticion() -> HandleAppleNotificationRequestDTO:
    return HandleAppleNotificationRequestDTO(payload="jwt", ip_address="17.0.0.1")


def _apple(user, *, creado=None) -> UserOAuthAccount:
    vinculo = UserOAuthAccount.create(
        user.id,
        OAuthProvider.APPLE,
        SUB,
        "abc@privaterelay.appleid.com",
        refresh_token_cifrado=cifrado().cifra("rt-1", contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE),
        client_id=SERVICES_ID,
        is_private_email=True,
    )
    vinculo._created_at = creado or AHORA - timedelta(days=1)
    return vinculo


async def _con(uow, user, *vinculos, sesion=True):
    async with uow:
        await uow.users.save(user)
        for vinculo in vinculos:
            await uow.oauth_accounts.save(vinculo)
        if sesion:
            await uow.refresh_tokens.save(RefreshToken.create(user.id, "token-de-sesion"))
    return user


async def _estado(uow, user):
    async with uow:
        apple = await uow.oauth_accounts.find_by_user_id_and_provider(user.id, OAuthProvider.APPLE)
        cuenta_ = await uow.users.find_by_id(user.id)
        activas = await uow.refresh_tokens.count_active_for_user(user.id)
        cola = uow.apple_revocations.todas()
    return apple, cuenta_, activas, cola


@pytest.mark.parametrize(
    "tipo", [TipoDeAvisoDeApple.PERMISO_RETIRADO, TipoDeAvisoDeApple.CUENTA_BORRADA]
)
async def test_n1_consent_revoked_or_account_delete_unlinks_and_closes_sessions(tipo):
    """
    Given: Una cuenta con contraseña, Apple (con token) y una sesión
    When: Apple avisa de que retiró el permiso (o borró su Apple ID)
    Then: unlinked; sin vínculo ni sesiones; su token revocado ya; la cuenta sigue activa;
          al log de seguridad como desvinculado por un aviso de Apple, con la red
    """
    uow, apple, audit = InMemoryUnitOfWork(), AppleFalso(), MagicMock()
    user = cuenta()
    await _con(uow, user, _apple(user))

    respuesta = await _caso(uow, _aviso(tipo), apple=apple, audit=audit).execute(_peticion())

    assert respuesta.result == "unlinked"
    vinculo, guardada, activas, cola = await _estado(uow, user)
    assert vinculo is None and activas == 0 and cola == []
    assert guardada is not None and guardada.is_active and not guardada.is_anonymized
    assert apple.revocados == [("rt-1", SERVICES_ID)]
    kwargs = audit.log_oauth_account_unlinked.call_args.kwargs
    assert kwargs["provider"] == OAuthProvider.APPLE
    assert kwargs["via"] == "apple_notification"
    assert kwargs["user_id"] == str(user.id)
    assert kwargs["ip_address"] == "17.0.0.1"


async def test_n2_apple_only_account_is_unlinked_but_never_deleted():
    """
    Given: Una cuenta solo de Apple (sin contraseña ni otro proveedor)
    When: Apple avisa account-delete
    Then: unlinked; la cuenta sigue ahí, sin forma de entrar hasta «¿Olvidaste tu contraseña?»
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    await _con(uow, user, _apple(user))

    respuesta = await _caso(uow, _aviso(TipoDeAvisoDeApple.CUENTA_BORRADA)).execute(_peticion())

    assert respuesta.result == "unlinked"
    vinculo, guardada, _, _ = await _estado(uow, user)
    assert vinculo is None
    assert guardada is not None and not guardada.is_anonymized and not guardada.has_password


async def test_n3_the_same_notification_twice_leaves_the_same_result():
    """Given el mismo aviso dos veces / When se atienden / Then unlinked y luego ignored."""
    uow, apple, audit = InMemoryUnitOfWork(), AppleFalso(), MagicMock()
    user = cuenta()
    await _con(uow, user, _apple(user))
    caso = _caso(uow, _aviso(TipoDeAvisoDeApple.PERMISO_RETIRADO), apple=apple, audit=audit)

    primera = await caso.execute(_peticion())
    segunda = await caso.execute(_peticion())

    assert (primera.result, segunda.result) == ("unlinked", "ignored")
    assert len(apple.revocados) == 1
    assert audit.log_oauth_account_unlinked.call_count == 1


async def test_n4_an_unknown_subject_is_ignored():
    """Given un sub sin vínculo / When avisa consent-revoked / Then ignored; nada cambia."""
    uow, audit = InMemoryUnitOfWork(), MagicMock()
    user = cuenta()
    await _con(uow, user, _apple(user))

    respuesta = await _caso(
        uow, _aviso(TipoDeAvisoDeApple.PERMISO_RETIRADO, sub="otro-sub"), audit=audit
    ).execute(_peticion())

    assert respuesta.result == "ignored"
    vinculo, _, activas, _ = await _estado(uow, user)
    assert vinculo is not None and activas == 1
    audit.log_oauth_account_unlinked.assert_not_called()


async def test_n5_an_event_older_than_the_link_is_ignored():
    """
    Given: Un vínculo hecho hoy (tras retirar el permiso y volver a vincular)
    When: Llega (o se repite) el consent-revoked de ayer
    Then: ignored; el vínculo nuevo y las sesiones siguen
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user, creado=AHORA))

    respuesta = await _caso(
        uow, _aviso(TipoDeAvisoDeApple.PERMISO_RETIRADO, ocurrio=AHORA - timedelta(seconds=1))
    ).execute(_peticion())

    assert respuesta.result == "ignored"
    vinculo, _, activas, _ = await _estado(uow, user)
    assert vinculo is not None and activas == 1


async def test_n5b_an_event_at_the_link_instant_or_without_time_applies():
    """Given un aviso del mismo instante del vínculo, o sin fecha / When llega / Then aplica."""
    for ocurrio in (AHORA, None):
        uow = InMemoryUnitOfWork()
        user = cuenta()
        await _con(uow, user, _apple(user, creado=AHORA))

        respuesta = await _caso(
            uow, _aviso(TipoDeAvisoDeApple.PERMISO_RETIRADO, ocurrio=ocurrio)
        ).execute(_peticion())

        assert respuesta.result == "unlinked", ocurrio


async def test_n6_when_apple_fails_the_revocation_stays_queued():
    """Given Apple no revoca / When avisa consent-revoked / Then unlinked; en la cola."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))

    respuesta = await _caso(
        uow, _aviso(TipoDeAvisoDeApple.PERMISO_RETIRADO), apple=AppleFalso(falla_la_revocacion=True)
    ).execute(_peticion())

    assert respuesta.result == "unlinked"
    _, _, _, cola = await _estado(uow, user)
    assert [(r.client_id, r.attempts) for r in cola] == [(SERVICES_ID, 1)]


async def test_n7_email_disabled_records_when_and_keeps_everything_else():
    """Given Apple vinculado / When avisa email-disabled / Then recorded; lo demás igual."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))

    respuesta = await _caso(uow, _aviso(TipoDeAvisoDeApple.CORREO_DESACTIVADO)).execute(_peticion())

    assert respuesta.result == "recorded"
    vinculo, _, activas, cola = await _estado(uow, user)
    assert vinculo is not None and vinculo.email_relay_disabled_at == AHORA
    assert activas == 1 and cola == []


async def test_n7b_email_disabled_without_time_records_now():
    """Given un email-disabled sin fecha / When llega / Then se apunta la hora de ahora."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))

    await _caso(uow, _aviso(TipoDeAvisoDeApple.CORREO_DESACTIVADO, ocurrio=None)).execute(
        _peticion()
    )

    vinculo, _, _, _ = await _estado(uow, user)
    assert vinculo.email_relay_disabled_at is not None


async def test_n8_email_disabled_twice_is_the_same_as_once():
    """Given email-disabled dos veces / When se atienden / Then el mismo estado."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))
    caso = _caso(uow, _aviso(TipoDeAvisoDeApple.CORREO_DESACTIVADO))

    await caso.execute(_peticion())
    segunda = await caso.execute(_peticion())

    assert segunda.result == "recorded"
    vinculo, _, _, _ = await _estado(uow, user)
    assert vinculo.email_relay_disabled_at == AHORA


async def test_n9_email_enabled_clears_the_record():
    """Given desactivado / When avisa email-enabled después / Then activo otra vez."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    vinculo = _apple(user)
    vinculo.desactiva_el_reenvio(AHORA - timedelta(hours=1))
    await _con(uow, user, vinculo)

    respuesta = await _caso(uow, _aviso(TipoDeAvisoDeApple.CORREO_ACTIVADO)).execute(_peticion())

    assert respuesta.result == "recorded"
    guardado, _, _, _ = await _estado(uow, user)
    assert guardado.email_relay_disabled_at is None


async def test_n10_email_disabled_for_an_unknown_subject_is_ignored():
    """Given un sub sin vínculo / When avisa email-disabled / Then ignored."""
    uow = InMemoryUnitOfWork()

    respuesta = await _caso(
        uow, _aviso(TipoDeAvisoDeApple.CORREO_DESACTIVADO, sub="nadie")
    ).execute(_peticion())

    assert respuesta.result == "ignored"


async def test_n11_an_unknown_type_is_ignored():
    """Given un tipo que no conocemos / When llega / Then ignored; el vínculo sigue."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))

    respuesta = await _caso(uow, _aviso(None)).execute(_peticion())

    assert respuesta.result == "ignored"
    vinculo, _, activas, _ = await _estado(uow, user)
    assert vinculo is not None and vinculo.email_relay_disabled_at is None and activas == 1


async def test_n12_an_invalid_notification_raises_and_changes_nothing():
    """Given un aviso que no vale / When llega / Then AvisoDeAppleInvalidoError; nada cambia."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))

    with pytest.raises(AvisoDeAppleInvalidoError):
        await _caso(uow, None).execute(_peticion())

    vinculo, _, activas, _ = await _estado(uow, user)
    assert vinculo is not None and activas == 1


async def test_n13_only_the_account_of_that_subject_is_touched():
    """Given otra cuenta con su sesión / When avisa consent-revoked de la primera / Then la otra igual."""
    uow = InMemoryUnitOfWork()
    user, otra = cuenta(), cuenta("otra@example.com")
    await _con(uow, user, _apple(user))
    await _con(uow, otra)

    await _caso(uow, _aviso(TipoDeAvisoDeApple.PERMISO_RETIRADO)).execute(_peticion())

    _, _, activas_de_la_otra, _ = await _estado(uow, otra)
    assert activas_de_la_otra == 1


async def test_l1_the_log_never_carries_the_subject(caplog):
    """Given cada tipo de aviso / When se atiende / Then el `sub` no sale en el log."""
    caplog.set_level(logging.DEBUG)
    for tipo in [*TipoDeAvisoDeApple, None]:
        uow = InMemoryUnitOfWork()
        user = cuenta()
        await _con(uow, user, _apple(user))
        await _caso(uow, _aviso(tipo)).execute(_peticion())

    assert SUB not in caplog.text
    assert "consent-revoked: unlinked" in caplog.text


async def test_n14_the_account_is_locked_before_the_link():
    """
    Given: Un Apple vinculado
    When: Apple avisa consent-revoked
    Then: Se bloquea la cuenta y después el vínculo (el orden del ADR-059)
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))
    orden: list[str] = []
    cuenta_, vinculo = uow.users.find_by_id_for_update, uow.oauth_accounts.find_by_id_for_update

    async def bloquea_la_cuenta(user_id):
        orden.append("cuenta")
        return await cuenta_(user_id)

    async def bloquea_el_vinculo(vinculo_id):
        orden.append("vinculo")
        return await vinculo(vinculo_id)

    uow.users.find_by_id_for_update = bloquea_la_cuenta
    uow.oauth_accounts.find_by_id_for_update = bloquea_el_vinculo

    await _caso(uow, _aviso(TipoDeAvisoDeApple.PERMISO_RETIRADO)).execute(_peticion())

    assert orden == ["cuenta", "vinculo"]


async def test_n15_a_link_removed_while_waiting_for_the_lock_is_ignored():
    """
    Given: Otro aviso igual quita el vínculo mientras este espera al bloqueo
    When: Este lo lee otra vez, ya bloqueado
    Then: ignored; nada se encola ni se revoca dos veces
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    user = cuenta()
    await _con(uow, user, _apple(user))

    async def ya_no_esta(_vinculo_id):
        return None

    uow.oauth_accounts.find_by_id_for_update = ya_no_esta

    respuesta = await _caso(uow, _aviso(TipoDeAvisoDeApple.PERMISO_RETIRADO), apple=apple).execute(
        _peticion()
    )

    assert respuesta.result == "ignored"
    assert apple.revocados == []


async def test_n16_a_link_remade_while_waiting_for_the_lock_is_not_touched():
    """
    Given: Al bloquearlo, el vínculo leído es uno hecho después del evento
    When: Se comprueba otra vez
    Then: ignored
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))
    nuevo = _apple(user, creado=AHORA + timedelta(minutes=1))

    async def el_nuevo(_vinculo_id):
        return nuevo

    uow.oauth_accounts.find_by_id_for_update = el_nuevo

    respuesta = await _caso(uow, _aviso(TipoDeAvisoDeApple.PERMISO_RETIRADO)).execute(_peticion())

    assert respuesta.result == "ignored"
