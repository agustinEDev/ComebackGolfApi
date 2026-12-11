"""
Atender los avisos de servidor a servidor de Apple (ADR-062, decisiones del 3 dic 2026).

| Caso | Aviso            | Cuenta del `sub`                         | Resultado                       |
|------|------------------|------------------------------------------|---------------------------------|
| N1   | consent-revoked  | con contraseña, Apple con token, sesión  | unlinked: sin vínculo ni        |
|      | / account-delete |                                          | sesiones, token revocado, al    |
|      |                  |                                          | log, correo «Has dejado de usar |
|      |                  |                                          | Apple» (con contraseña)         |
| N2   | consent-revoked  | solo Apple                               | unlinked; la cuenta sigue;      |
|      |                  |                                          | correo sin contraseña ni Google |
| N2b  | account-delete   | Apple y Google, sin contraseña           | unlinked; correo con Google     |
| C1   | account-delete   | solo Apple, nada la retiene              | deleted: anonimizada como la    |
|      |                  |                                          | borra su dueño (deleted_via_    |
|      |                  |                                          | apple, correo de cuenta         |
|      |                  |                                          | eliminada, buzón, revocado); sin|
|      |                  |                                          | el correo de Apple quitado      |
| C2   | account-delete   | solo Apple, algo la retiene              | deletion_pending: sin vínculo   |
|      |                  |                                          | ni sesiones, pendiente, sin     |
|      |                  |                                          | correo, revocado                |
| C3   | account-delete   | solo Apple, administrador                | unlinked (nunca se borra)       |
| N3   | el mismo dos veces                                          | unlinked y luego ignored        |
| N4   | consent-revoked  | sub sin vínculo                          | ignored, nada cambia            |
| N5   | anterior al vínculo (vínculo rehecho después)               | ignored; del mismo instante sí  |
| N6   | Apple falla al revocar                                      | unlinked; el token en la cola   |
| N7   | email-disabled / -enabled, sus repeticiones y los tardíos   | recorded, por la hora del evento|
| N10  | email-disabled de un sub sin vínculo                        | ignored                         |
| N11  | tipo desconocido                                            | ignored, nada cambia            |
| N12  | aviso inválido                                              | AvisoDeAppleInvalidoError       |
| N13  | otra cuenta con su sesión                                   | intacta                         |
| N14  | la cuenta se bloquea antes que el vínculo                   |                                 |
| N15  | el vínculo desaparece o es otro al bloquearlo               | ignored                         |
| L1   | el log no lleva el sub                                      |                                 |
"""

import logging
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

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
from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.services.borrado_por_apple import BorradoPorApple
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.remata_el_borrado import RemataElBorrado
from src.modules.user.application.use_cases.handle_apple_notification_use_case import (
    HandleAppleNotificationUseCase,
)
from src.modules.user.domain.entities.refresh_token import RefreshToken
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.value_objects.account_blocker import (
    AccountBlocker,
    BlockerRole,
    BlockerType,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from tests.unit.modules.user.apple_de_prueba import SERVICES_ID, AppleFalso, cifrado, cuenta

pytestmark = pytest.mark.asyncio

SUB = "apple-sub-1"
AHORA = ahora_utc_sin_zona()
PERMISO = TipoDeAvisoDeApple.PERMISO_RETIRADO
BORRADO = TipoDeAvisoDeApple.CUENTA_BORRADA


class _Lector(ILectorDeAvisosDeApple):
    """Devuelve el aviso que se le diga, o lo rechaza."""

    def __init__(self, aviso: AvisoDeApple | None):
        self.aviso = aviso

    async def lee(self, payload: str) -> AvisoDeApple:
        if self.aviso is None:
            raise AvisoDeAppleInvalidoError("Invalid Apple notification")
        return self.aviso


class _Actividad:
    """Lo que retiene la cuenta: nada, o un torneo en juego."""

    def __init__(self, retiene: bool):
        self.retiene = retiene

    async def lo_que_la_retiene(self, user_id):
        if not self.retiene:
            return []
        return [AccountBlocker(BlockerType.COMPETITION, "c-1", "Copa", BlockerRole.ENROLLED)]

    async def retira_sus_solicitudes(self, user_id):
        return 0


class _BorraSusDatos:
    """El borrador de datos personales: sus vínculos y sus sesiones, como el de verdad."""

    def __init__(self, uow):
        self._uow = uow

    async def borra_los_de(self, user_id):
        vinculos = await self._uow.oauth_accounts.find_by_user_id(user_id)
        for vinculo in vinculos:
            await self._uow.oauth_accounts.delete(vinculo)
        tokens = await self._uow.refresh_tokens.revoke_all_for_user(user_id)
        return {"user_oauth_accounts": len(vinculos), "refresh_tokens": tokens}


class _Piezas:
    """El caso de uso con sus dobles, para mirarlos después."""

    def __init__(self, uow, aviso, *, apple=None, retiene=False):
        self.apple = apple or AppleFalso()
        self.audit = MagicMock()
        self.email = AsyncMock()
        self.buzon = AsyncMock()
        revocaciones = IntentaLasRevocaciones(uow, self.apple, cifrado())
        borrado = BorradoPorApple(
            AnonimizaLaCuenta(_Actividad(retiene), [_BorraSusDatos(uow)]),
            RemataElBorrado(
                email_service=self.email,
                buzon=self.buzon,
                security_audit=self.audit,
                quick_match_purge=AsyncMock(),
                revocaciones=revocaciones,
            ),
        )
        self.caso = HandleAppleNotificationUseCase(
            uow,
            _Lector(aviso),
            revocaciones,
            borrado,
            email_service=self.email,
            security_audit=self.audit,
        )

    async def execute(self):
        return await self.caso.execute(
            HandleAppleNotificationRequestDTO(payload="jwt", ip_address="17.0.0.1")
        )


def _aviso(tipo, *, sub=SUB, ocurrio=AHORA) -> AvisoDeApple:
    return AvisoDeApple(tipo=tipo, subject=sub, ocurrio=ocurrio)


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


def _google(user) -> UserOAuthAccount:
    return UserOAuthAccount.create(user.id, OAuthProvider.GOOGLE, "g-1", "ana@example.com")


async def _con(uow, user, *vinculos, sesion=True):
    async with uow:
        await uow.users.save(user)
        for vinculo in vinculos:
            await uow.oauth_accounts.save(vinculo)
        if sesion:
            await uow.refresh_tokens.save(RefreshToken.create(user.id, f"sesion-{user.id}"))
    return user


async def _estado(uow, user):
    async with uow:
        apple = await uow.oauth_accounts.find_by_user_id_and_provider(user.id, OAuthProvider.APPLE)
        guardada = await uow.users.find_by_id(user.id)
        activas = await uow.refresh_tokens.count_active_for_user(user.id)
        cola = uow.apple_revocations.todas()
    return apple, guardada, activas, cola


@pytest.mark.parametrize("tipo", [PERMISO, BORRADO])
async def test_n1_with_a_password_unlinks_closes_sessions_and_emails(tipo):
    """
    Given: Una cuenta con contraseña, Apple (con token) y una sesión
    When: Apple avisa consent-revoked (o account-delete)
    Then: unlinked; sin vínculo ni sesiones; su token revocado; la cuenta sigue activa; al
          log como desvinculado por un aviso de Apple, con la red; el correo de Apple
          quitado, que dice que entre con su contraseña
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))
    piezas = _Piezas(uow, _aviso(tipo))

    respuesta = await piezas.execute()

    assert respuesta.result == "unlinked"
    vinculo, guardada, activas, cola = await _estado(uow, user)
    assert vinculo is None and activas == 0 and cola == []
    assert guardada.is_active and not guardada.is_anonymized
    assert piezas.apple.revocados == [("rt-1", SERVICES_ID)]
    kwargs = piezas.audit.log_oauth_account_unlinked.call_args.kwargs
    assert (kwargs["provider"], kwargs["via"]) == (OAuthProvider.APPLE, "apple_notification")
    assert (kwargs["user_id"], kwargs["ip_address"]) == (str(user.id), "17.0.0.1")
    piezas.email.send_apple_sign_in_stopped_notice.assert_awaited_once_with(
        "ana@example.com", "Ana", has_password=True, has_google=False
    )
    piezas.email.send_account_deleted_notice.assert_not_awaited()


async def test_n2_consent_revoked_of_an_apple_only_account_never_deletes_it():
    """
    Given: Una cuenta solo de Apple (sin contraseña ni otro proveedor)
    When: Apple avisa consent-revoked
    Then: unlinked; la cuenta sigue; el correo dice que cree una contraseña
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    await _con(uow, user, _apple(user))
    piezas = _Piezas(uow, _aviso(PERMISO))

    respuesta = await piezas.execute()

    assert respuesta.result == "unlinked"
    vinculo, guardada, _, _ = await _estado(uow, user)
    assert vinculo is None and not guardada.is_anonymized
    assert guardada.apple_deletion_requested_at is None
    piezas.email.send_apple_sign_in_stopped_notice.assert_awaited_once_with(
        "ana@example.com", "Ana", has_password=False, has_google=False
    )


async def test_n2b_account_delete_with_google_left_unlinks_and_says_google():
    """
    Given: Una cuenta sin contraseña con Apple y Google
    When: Apple avisa account-delete
    Then: unlinked (le queda Google: no se borra); el correo dice que entre con Google
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    await _con(uow, user, _apple(user), _google(user))
    piezas = _Piezas(uow, _aviso(BORRADO))

    respuesta = await piezas.execute()

    assert respuesta.result == "unlinked"
    _, guardada, _, _ = await _estado(uow, user)
    assert not guardada.is_anonymized
    piezas.email.send_apple_sign_in_stopped_notice.assert_awaited_once_with(
        "ana@example.com", "Ana", has_password=False, has_google=True
    )


async def test_c1_account_delete_of_an_apple_only_account_deletes_it_like_its_owner():
    """
    Given: Una cuenta solo de Apple que nada retiene, con su sesión
    When: Apple avisa account-delete
    Then: deleted: anonimizada; al log como `deleted_via_apple`; el correo de cuenta
          eliminada y el aviso al buzón; su token revocado; sin el correo de Apple quitado
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    await _con(uow, user, _apple(user))
    piezas = _Piezas(uow, _aviso(BORRADO))

    respuesta = await piezas.execute()

    assert respuesta.result == "deleted"
    vinculo, guardada, activas, cola = await _estado(uow, user)
    assert guardada.is_anonymized and vinculo is None and activas == 0 and cola == []
    kwargs = piezas.audit.log_account_deleted_by_owner.call_args.kwargs
    assert (kwargs["outcome"], kwargs["user_id"]) == ("deleted_via_apple", str(user.id))
    piezas.email.send_account_deleted_notice.assert_awaited_once_with("ana@example.com", "Ana")
    assert "Apple ID" in piezas.buzon.send.call_args.kwargs["text"]
    assert piezas.apple.revocados == [("rt-1", SERVICES_ID)]
    piezas.email.send_apple_sign_in_stopped_notice.assert_not_awaited()


async def test_c2_account_delete_blocked_leaves_it_pending_unlinked_and_silent():
    """
    Given: Una cuenta solo de Apple en un torneo en juego
    When: Apple avisa account-delete
    Then: deletion_pending: no anonimizada; sin vínculo ni sesiones; pendiente desde ahora;
          su token revocado; ningún correo
    """
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    await _con(uow, user, _apple(user))
    piezas = _Piezas(uow, _aviso(BORRADO), retiene=True)

    respuesta = await piezas.execute()

    assert respuesta.result == "deletion_pending"
    vinculo, guardada, activas, cola = await _estado(uow, user)
    assert not guardada.is_anonymized and guardada.apple_deletion_requested_at is not None
    assert vinculo is None and activas == 0 and cola == []
    assert piezas.apple.revocados == [("rt-1", SERVICES_ID)]
    piezas.email.send_apple_sign_in_stopped_notice.assert_not_awaited()
    piezas.email.send_account_deleted_notice.assert_not_awaited()
    piezas.audit.log_oauth_account_unlinked.assert_called_once()


async def test_c3_an_apple_only_administrator_is_never_deleted():
    """Given un administrador solo de Apple / When account-delete / Then unlinked, no borrado."""
    uow = InMemoryUnitOfWork()
    user = cuenta(con_contrasena=False)
    user.set_is_admin(True)
    await _con(uow, user, _apple(user))

    respuesta = await _Piezas(uow, _aviso(BORRADO)).execute()

    assert respuesta.result == "unlinked"
    _, guardada, _, _ = await _estado(uow, user)
    assert not guardada.is_anonymized and guardada.apple_deletion_requested_at is None


async def test_n3_the_same_notification_twice_leaves_the_same_result():
    """Given el mismo aviso dos veces / When se atienden / Then unlinked y luego ignored."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))
    piezas = _Piezas(uow, _aviso(PERMISO))

    primera, segunda = await piezas.execute(), await piezas.execute()

    assert (primera.result, segunda.result) == ("unlinked", "ignored")
    assert len(piezas.apple.revocados) == 1
    assert piezas.audit.log_oauth_account_unlinked.call_count == 1
    assert piezas.email.send_apple_sign_in_stopped_notice.await_count == 1


async def test_n4_an_unknown_subject_is_ignored():
    """Given un sub sin vínculo / When avisa consent-revoked / Then ignored; nada cambia."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))
    piezas = _Piezas(uow, _aviso(PERMISO, sub="otro-sub"))

    assert (await piezas.execute()).result == "ignored"

    vinculo, _, activas, _ = await _estado(uow, user)
    assert vinculo is not None and activas == 1
    piezas.audit.log_oauth_account_unlinked.assert_not_called()
    piezas.email.send_apple_sign_in_stopped_notice.assert_not_awaited()


@pytest.mark.parametrize(
    ("diferencia", "resultado"),
    [(timedelta(seconds=-1), "ignored"), (timedelta(0), "unlinked")],
)
async def test_n5_an_event_older_than_the_link_is_ignored(diferencia, resultado):
    """
    Given: Un vínculo hecho ahora (tras retirar el permiso y volver a vincular)
    When: Llega (o se repite) un consent-revoked de un segundo antes, o del mismo instante
    Then: El de antes, ignored (el vínculo nuevo y las sesiones siguen); el del mismo
          instante, se aplica
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user, creado=AHORA))

    respuesta = await _Piezas(uow, _aviso(PERMISO, ocurrio=AHORA + diferencia)).execute()

    assert respuesta.result == resultado


@pytest.mark.parametrize(
    ("evento", "resultado"),
    [
        # Apple da segundos enteros; el vínculo, microsegundos: el mismo segundo cuenta
        (datetime(2026, 12, 3, 10, 0, 0), "unlinked"),
        (datetime(2026, 12, 3, 10, 0, 1), "unlinked"),
        # El segundo anterior: el aviso es del vínculo de antes
        (datetime(2026, 12, 3, 9, 59, 59), "ignored"),
    ],
)
async def test_n5b_the_link_time_is_compared_to_the_second(evento, resultado):
    """
    Given: Un vínculo hecho a las 10:00:00.700
    When: Llega un consent-revoked de las 10:00:00, de las 10:00:01 o de las 09:59:59
    Then: Los dos primeros se aplican; el de antes del segundo del vínculo, ignored
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user, creado=datetime(2026, 12, 3, 10, 0, 0, 700_000)))

    respuesta = await _Piezas(uow, _aviso(PERMISO, ocurrio=evento)).execute()

    assert respuesta.result == resultado


async def test_n6_when_apple_fails_the_revocation_stays_queued():
    """Given Apple no revoca / When avisa consent-revoked / Then unlinked; en la cola."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))

    respuesta = await _Piezas(
        uow, _aviso(PERMISO), apple=AppleFalso(falla_la_revocacion=True)
    ).execute()

    assert respuesta.result == "unlinked"
    _, _, _, cola = await _estado(uow, user)
    assert [(r.client_id, r.attempts) for r in cola] == [(SERVICES_ID, 1)]


async def test_n7_email_relay_events_are_recorded_by_their_event_time():
    """
    Given: Apple vinculado, con una sesión
    When: email-disabled, el mismo otra vez, un email-enabled ANTERIOR y uno posterior
    Then: recorded cada vez; desactivado desde el primero; el anterior no lo deshace; el
          posterior lo activa; las sesiones y la cola, intactas
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))
    pasos = [
        (TipoDeAvisoDeApple.CORREO_DESACTIVADO, AHORA, AHORA),
        (TipoDeAvisoDeApple.CORREO_DESACTIVADO, AHORA, AHORA),
        # Uno de la misma hora que el último apuntado: nada cambia
        (TipoDeAvisoDeApple.CORREO_ACTIVADO, AHORA, AHORA),
        (TipoDeAvisoDeApple.CORREO_ACTIVADO, AHORA - timedelta(minutes=1), AHORA),
        (TipoDeAvisoDeApple.CORREO_ACTIVADO, AHORA + timedelta(minutes=1), None),
    ]

    for tipo, cuando, esperado in pasos:
        respuesta = await _Piezas(uow, _aviso(tipo, ocurrio=cuando)).execute()
        assert respuesta.result == "recorded"
        vinculo, _, activas, cola = await _estado(uow, user)
        assert vinculo.email_relay_disabled_at == esperado, (tipo, cuando)
        assert activas == 1 and cola == []


async def test_n10_email_disabled_for_an_unknown_subject_is_ignored():
    """Given un sub sin vínculo / When avisa email-disabled / Then ignored."""
    respuesta = await _Piezas(
        InMemoryUnitOfWork(), _aviso(TipoDeAvisoDeApple.CORREO_DESACTIVADO, sub="nadie")
    ).execute()

    assert respuesta.result == "ignored"


async def test_n11_an_unknown_type_is_ignored():
    """Given un tipo que no conocemos / When llega / Then ignored; el vínculo sigue."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))

    assert (await _Piezas(uow, _aviso(None)).execute()).result == "ignored"

    vinculo, _, activas, _ = await _estado(uow, user)
    assert vinculo is not None and vinculo.email_relay_disabled_at is None and activas == 1


async def test_n12_an_invalid_notification_raises_and_changes_nothing():
    """Given un aviso que no vale / When llega / Then AvisoDeAppleInvalidoError; nada cambia."""
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))

    with pytest.raises(AvisoDeAppleInvalidoError):
        await _Piezas(uow, None).execute()

    vinculo, _, activas, _ = await _estado(uow, user)
    assert vinculo is not None and activas == 1


async def test_n13_only_the_account_of_that_subject_is_touched():
    """Given otra cuenta con su sesión / When consent-revoked de la primera / Then la otra igual."""
    uow = InMemoryUnitOfWork()
    user, otra = cuenta(), cuenta("otra@example.com")
    await _con(uow, user, _apple(user))
    await _con(uow, otra)

    await _Piezas(uow, _aviso(PERMISO)).execute()

    _, _, activas_de_la_otra, _ = await _estado(uow, otra)
    assert activas_de_la_otra == 1


async def test_n14_the_account_is_locked_before_the_link():
    """Given un Apple vinculado / When consent-revoked / Then cuenta y luego vínculo (ADR-059)."""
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

    await _Piezas(uow, _aviso(PERMISO)).execute()

    assert orden == ["cuenta", "vinculo"]


@pytest.mark.parametrize("al_bloquear", ["ya_no_esta", "rehecho_despues"])
async def test_n15_a_link_gone_or_remade_while_waiting_for_the_lock_is_ignored(al_bloquear):
    """
    Given: Al bloquearlo, el vínculo ya no está (otro aviso igual lo quitó) o es uno hecho
           después del evento
    When: Se comprueba otra vez
    Then: ignored; nada se revoca
    """
    uow = InMemoryUnitOfWork()
    user = cuenta()
    await _con(uow, user, _apple(user))
    nuevo = _apple(user, creado=AHORA + timedelta(minutes=1))

    async def otro(_vinculo_id):
        return None if al_bloquear == "ya_no_esta" else nuevo

    uow.oauth_accounts.find_by_id_for_update = otro
    piezas = _Piezas(uow, _aviso(PERMISO))

    assert (await piezas.execute()).result == "ignored"
    assert piezas.apple.revocados == []


async def test_l1_the_log_never_carries_the_subject(caplog):
    """Given cada tipo de aviso / When se atiende / Then el `sub` no sale en el log."""
    caplog.set_level(logging.DEBUG)
    for tipo in [*TipoDeAvisoDeApple, None]:
        uow = InMemoryUnitOfWork()
        user = cuenta()
        await _con(uow, user, _apple(user))
        await _Piezas(uow, _aviso(tipo)).execute()

    assert SUB not in caplog.text
    assert "consent-revoked: unlinked" in caplog.text
