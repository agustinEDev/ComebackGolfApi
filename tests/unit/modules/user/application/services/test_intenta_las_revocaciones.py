"""
La revocación al momento (ADR-060): tras confirmar lo que encoló, revoca y saca de la
cola; si Apple falla, apunta el fallo y la deja; sin Apple configurado, no toca nada.
Nunca lanza, y al log solo va el tipo del error.
"""

import logging

import pytest

from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
    CONTEXTO_SELLO_DE_VUELTA,
)
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.apple_de_prueba import SERVICES_ID, AppleFalso, cifrado

pytestmark = pytest.mark.asyncio


async def _encolada(uow, token="rt-secreto", contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE):
    revocacion = RevocacionPendiente.encola(cifrado().cifra(token, contexto=contexto), SERVICES_ID)
    async with uow:
        await uow.apple_revocations.save(revocacion)
    return revocacion


async def _cola(uow):
    async with uow:
        return uow.apple_revocations.todas()


async def test_intenta_revoked_one_leaves_the_queue():
    """
    Given: Una revocación encolada y Apple que responde
    When: Se intenta
    Then: Apple revoca el token en claro con su client id; sale de la cola; cuenta 1
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    revocacion = await _encolada(uow)

    hechas = await IntentaLasRevocaciones(uow, apple, cifrado()).intenta([revocacion, None])

    assert hechas == 1
    assert apple.revocados == [("rt-secreto", SERVICES_ID)]
    assert await _cola(uow) == []


async def test_intenta_failure_stays_queued_with_attempt_and_no_secret_in_log(caplog):
    """
    Given: Apple que falla al revocar
    When: Se intenta
    Then: No lanza; sigue en la cola con un intento; el log no lleva el token
    """
    uow = InMemoryUnitOfWork()
    revocacion = await _encolada(uow)
    caplog.set_level(logging.WARNING)

    hechas = await IntentaLasRevocaciones(
        uow, AppleFalso(falla_la_revocacion=True), cifrado()
    ).intenta([revocacion])

    assert hechas == 0
    assert [r.attempts for r in await _cola(uow)] == [1]
    assert "rt-secreto" not in caplog.text and SERVICES_ID not in caplog.text


async def test_intenta_unreadable_token_stays_queued():
    """
    Given: Un token que ninguna clave configurada abre
    When: Se intenta
    Then: Ni se llama a Apple; sigue en la cola, ya agotada (no saldrá nunca)
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    revocacion = await _encolada(uow, contexto=CONTEXTO_SELLO_DE_VUELTA)

    await IntentaLasRevocaciones(uow, apple, cifrado()).intenta([revocacion])

    assert apple.revocados == []
    (fila,) = await _cola(uow)
    assert fila.agotada


async def test_intenta_without_apple_configured_does_nothing():
    """
    Given: Apple apagado (sin servicio ni cifrado)
    When: Se intenta
    Then: 0, y la cola como estaba (sin intentos apuntados)
    """
    uow = InMemoryUnitOfWork()
    revocacion = await _encolada(uow)

    assert await IntentaLasRevocaciones(uow, None, None).intenta([revocacion]) == 0
    assert [r.attempts for r in await _cola(uow)] == [0]


def _identidad(**cambios):
    from src.modules.user.application.ports.identidad_externa import IdentidadExterna
    from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider

    datos = {
        "provider": OAuthProvider.APPLE,
        "subject": "s",
        "email": None,
        "email_verified": False,
        "first_name": "",
        "last_name": "",
        "refresh_token": "rt-fresco",
        "client_id": SERVICES_ID,
    }
    datos.update(cambios)
    return IdentidadExterna(**datos)


async def test_fresh_token_is_queued_then_revoked_and_dequeued():
    """
    Given: El token recién canjeado de un acceso rechazado
    When: Se revoca
    Then: Apple lo revoca con su client id y la cola queda vacía
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()

    assert await IntentaLasRevocaciones(uow, apple, cifrado()).revoca_el_token_fresco(_identidad())
    assert apple.revocados == [("rt-fresco", SERVICES_ID)]
    assert await _cola(uow) == []


async def test_fresh_token_when_apple_fails_stays_queued_encrypted():
    """
    Given: Apple que no revoca
    When: Se revoca un token fresco
    Then: Queda en la cola, cifrado, con un intento
    """
    uow = InMemoryUnitOfWork()

    await IntentaLasRevocaciones(
        uow, AppleFalso(falla_la_revocacion=True), cifrado()
    ).revoca_el_token_fresco(_identidad())

    (fila,) = await _cola(uow)
    assert fila.attempts == 1 and "rt-fresco" not in fila.token_cifrado


@pytest.mark.parametrize(
    "identidad", [{"refresh_token": None}, {"client_id": None}], ids=["sin token", "sin client"]
)
async def test_fresh_token_missing_does_nothing(identidad):
    """
    Given: Una identidad sin token o sin client id
    When: Se revoca
    Then: Nada: ni cola ni Apple
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()

    assert not await IntentaLasRevocaciones(uow, apple, cifrado()).revoca_el_token_fresco(
        _identidad(**identidad)
    )
    assert apple.revocados == [] and await _cola(uow) == []


async def test_fresh_token_with_apple_disabled_does_nothing():
    """
    Given: Apple apagado
    When: Se revoca un token fresco
    Then: False y la cola, vacía
    """
    uow = InMemoryUnitOfWork()

    assert not await IntentaLasRevocaciones(uow, None, None).revoca_el_token_fresco(_identidad())
    assert await _cola(uow) == []


async def test_fresh_token_when_queueing_fails_is_revoked_directly():
    """
    Given: El Apple no está vinculado, pero el insert en la cola falla
    When: Se revoca un token fresco
    Then: Se intenta igual directamente en Apple, sin lanzar
    """
    from unittest.mock import AsyncMock

    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    uow.apple_revocations.save = AsyncMock(side_effect=RuntimeError("insert failed"))

    assert await IntentaLasRevocaciones(uow, apple, cifrado()).revoca_el_token_fresco(_identidad())
    assert apple.revocados == [("rt-fresco", SERVICES_ID)]


async def test_fresh_token_when_the_db_is_down_is_not_revoked():
    """
    Given: La base de datos rota: no se puede saber si ese Apple está vinculado
    When: Se revoca un token fresco
    Then: No se revoca (podría ser el de un vínculo), sin lanzar
    """
    from unittest.mock import AsyncMock, MagicMock

    rota = MagicMock()
    rota.__aenter__ = AsyncMock(side_effect=RuntimeError("db down"))
    apple = AppleFalso()

    assert not await IntentaLasRevocaciones(rota, apple, cifrado()).revoca_el_token_fresco(
        _identidad()
    )
    assert apple.revocados == []


@pytest.mark.parametrize("dueno", ["esta", "otra"])
async def test_fresh_token_of_a_linked_apple_is_never_revoked(dueno):
    """
    Given: Ese Apple (`sub`) ya vinculado a una cuenta (esta u otra)
    When: Se revoca su token fresco (un acceso o un vínculo rechazados)
    Then: Ni cola ni Apple: revocarlo podría cortar la autorización de ese vínculo
    """
    from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
    from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
    from src.modules.user.domain.value_objects.user_id import UserId

    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    async with uow:
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(UserId.generate(), OAuthProvider.APPLE, "s", f"{dueno}@x.com")
        )

    assert not await IntentaLasRevocaciones(uow, apple, cifrado()).revoca_el_token_fresco(
        _identidad()
    )
    assert apple.revocados == [] and await _cola(uow) == []


async def test_fresh_token_when_queueing_and_apple_both_fail_never_raises(caplog):
    """
    Given: Ni cola (el cifrado falla) ni Apple
    When: Se revoca un token fresco
    Then: False, sin lanzar, y el token no va al log
    """
    from unittest.mock import MagicMock

    roto = MagicMock()
    roto.cifra.side_effect = RuntimeError("bad key")
    caplog.set_level(logging.WARNING)

    hecho = await IntentaLasRevocaciones(
        InMemoryUnitOfWork(), AppleFalso(falla_la_revocacion=True), roto
    ).revoca_el_token_fresco(_identidad())

    assert hecho is False
    assert "rt-fresco" not in caplog.text


async def test_intenta_a_relinked_apple_dequeues_without_revoking():
    """
    Given: Una revocación encolada con su sub, y ese Apple vinculado otra vez
    When: Se intenta al momento
    Then: Sale de la cola sin llamar a Apple
    """
    from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
    from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
    from src.modules.user.domain.value_objects.user_id import UserId

    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    revocacion = RevocacionPendiente.encola(
        cifrado().cifra("rt", contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE),
        SERVICES_ID,
        subject="apple-sub-1",
    )
    async with uow:
        await uow.apple_revocations.save(revocacion)
        await uow.oauth_accounts.save(
            UserOAuthAccount.create(
                UserId.generate(), OAuthProvider.APPLE, "apple-sub-1", "x@x.com"
            )
        )

    await IntentaLasRevocaciones(uow, apple, cifrado()).intenta([revocacion])

    assert apple.revocados == [] and await _cola(uow) == []


async def test_intenta_permanent_error_gives_up_at_once(caplog):
    """
    Given: Una revocación que no puede salir nunca (client id ajeno; revisor M4)
    When: Se intenta al momento
    Then: Agotada ya, en la cola, con un ERROR con su id y sin secretos
    """
    from src.modules.user.application.ports.apple_sign_in_service_interface import (
        AppleRevocacionImposibleError,
    )

    class _Imposible(AppleFalso):
        async def revoca(self, refresh_token, client_id):
            raise AppleRevocacionImposibleError("Unknown Apple client id")

    uow = InMemoryUnitOfWork()
    revocacion = await _encolada(uow)
    caplog.set_level(logging.WARNING)

    await IntentaLasRevocaciones(uow, _Imposible(), cifrado()).intenta([revocacion])

    (fila,) = await _cola(uow)
    assert fila.agotada
    errores = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errores) == 1 and str(revocacion.id) in errores[0].getMessage()
    assert "rt-secreto" not in caplog.text and SERVICES_ID not in caplog.text
