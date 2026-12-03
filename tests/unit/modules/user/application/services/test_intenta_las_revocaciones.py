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
        return await uow.apple_revocations.find_pendientes(10)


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
    Given: Un token cifrado con otro contexto (no se abre como refresh token)
    When: Se intenta
    Then: Ni se llama a Apple; sigue en la cola
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    revocacion = await _encolada(uow, contexto=CONTEXTO_SELLO_DE_VUELTA)

    await IntentaLasRevocaciones(uow, apple, cifrado()).intenta([revocacion])

    assert apple.revocados == []
    assert len(await _cola(uow)) == 1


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
