"""
El reintento de la cola de revocaciones de Apple (ADR-060, PR 7a).

  Caso                                       | Resultado
  -------------------------------------------|------------------------------------------
  nueva (sin intentos)                       | Apple la revoca; sale de la cola
  Apple: el token ya no vale (invalid_grant) | sale de la cola (ya revocado)
  Apple falla                                | se queda: un intento más y su espera
  aún en su espera                           | ni se intenta
  agotada (MAXIMO_DE_INTENTOS)               | ni se intenta, se queda
  el último intento falla                    | se queda agotada; ERROR al log sin datos
  token que no se abre                       | falla como cualquier otro, sin lanzar
  más que la tanda                           | solo la tanda, las más antiguas
"""

import logging
from datetime import datetime, timedelta

import pytest

from src.modules.user.application.ports.apple_sign_in_service_interface import (
    AppleTokenYaInvalidoError,
)
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
    CONTEXTO_SELLO_DE_VUELTA,
)
from src.modules.user.application.services.reintenta_las_revocaciones import (
    ReintentaLasRevocaciones,
)
from src.modules.user.domain.entities.revocacion_pendiente import (
    MAXIMO_DE_INTENTOS,
    RevocacionPendiente,
)
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from tests.unit.modules.user.apple_de_prueba import SERVICES_ID, AppleFalso, cifrado

pytestmark = pytest.mark.asyncio

AHORA = datetime(2026, 12, 3, 12)


class _AppleYaRevocado(AppleFalso):
    async def revoca(self, refresh_token, client_id):
        raise AppleTokenYaInvalidoError("invalid_grant")


async def _encola(uow, *, fallos=0, ultimo=None, token="rt", contexto=None, creada=None):
    revocacion = RevocacionPendiente.encola(
        cifrado().cifra(token, contexto=contexto or CONTEXTO_REFRESH_TOKEN_DE_APPLE),
        SERVICES_ID,
    )
    if creada:
        revocacion._created_at = creada
    for _ in range(fallos):
        revocacion.anota_un_fallo(ultimo or AHORA - timedelta(days=1))
    async with uow:
        await uow.apple_revocations.save(revocacion)
    return revocacion


async def _vuelta(uow, apple, **kwargs):
    return await ReintentaLasRevocaciones(
        uow, apple, cifrado(), reloj=lambda: AHORA, **kwargs
    ).vuelta()


async def _cola(uow):
    async with uow:
        return await uow.apple_revocations.find_pendientes(100)


async def test_retry_new_revocation_is_revoked_and_dequeued():
    """
    Given: Una revocación recién encolada
    When: Se reintenta
    Then: Apple la revoca con su client id y sale de la cola
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    await _encola(uow)

    resumen = await _vuelta(uow, apple)

    assert apple.revocados == [("rt", SERVICES_ID)]
    assert (resumen.revocadas, resumen.fallidas) == (1, 0)
    assert await _cola(uow) == []


async def test_retry_token_already_invalid_is_dequeued():
    """
    Given: Apple dice que el token ya no vale (invalid_grant)
    When: Se reintenta
    Then: Sale de la cola, como revocado
    """
    uow = InMemoryUnitOfWork()
    await _encola(uow)

    resumen = await _vuelta(uow, _AppleYaRevocado())

    assert resumen.revocadas == 1
    assert await _cola(uow) == []


async def test_retry_failure_stays_with_one_more_attempt_and_its_wait():
    """
    Given: Una revocación con un fallo de hace un día, y Apple que falla
    When: Se reintenta
    Then: Se queda con dos intentos, y la siguiente a los 5 minutos de ahora
    """
    uow = InMemoryUnitOfWork()
    await _encola(uow, fallos=1)

    resumen = await _vuelta(uow, AppleFalso(falla_la_revocacion=True))

    (fila,) = await _cola(uow)
    assert resumen.fallidas == 1
    assert fila.attempts == 2
    assert fila.next_attempt_at == AHORA + timedelta(minutes=5)


async def test_retry_still_waiting_is_not_tried():
    """
    Given: Un fallo hace 30 segundos (espera de un minuto)
    When: Se reintenta
    Then: Ni se intenta
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    await _encola(uow, fallos=1, ultimo=AHORA - timedelta(seconds=30))

    resumen = await _vuelta(uow, apple)

    assert apple.revocados == [] and resumen.fallidas == 0
    assert len(await _cola(uow)) == 1


async def test_retry_exhausted_is_never_tried_again():
    """
    Given: Una revocación agotada
    When: Se reintenta, mucho después
    Then: Ni se intenta; se queda en la cola
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    await _encola(uow, fallos=MAXIMO_DE_INTENTOS, ultimo=AHORA - timedelta(days=30))

    await _vuelta(uow, apple)

    assert apple.revocados == []
    assert len(await _cola(uow)) == 1


async def test_retry_last_attempt_failing_gives_up_with_an_error_without_secrets(caplog):
    """
    Given: Una revocación a un fallo de agotarse
    When: El reintento falla
    Then: Agotada, en la cola, y un ERROR con su id (sin token ni client id)
    """
    uow = InMemoryUnitOfWork()
    revocacion = await _encola(uow, fallos=MAXIMO_DE_INTENTOS - 1, token="secreto-rt")
    caplog.set_level(logging.WARNING)

    resumen = await _vuelta(uow, AppleFalso(falla_la_revocacion=True))

    (fila,) = await _cola(uow)
    assert fila.agotada and resumen.agotadas == [revocacion.id]
    errores = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errores) == 1 and str(revocacion.id) in errores[0].getMessage()
    assert "secreto-rt" not in caplog.text and SERVICES_ID not in caplog.text


async def test_retry_unreadable_token_fails_without_raising():
    """
    Given: Un token cifrado con otro contexto (no se abre)
    When: Se reintenta
    Then: Cuenta como fallo; nada lanza; Apple ni se llama
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    await _encola(uow, contexto=CONTEXTO_SELLO_DE_VUELTA)

    resumen = await _vuelta(uow, apple)

    assert resumen.fallidas == 1 and apple.revocados == []


async def test_retry_takes_only_one_batch_oldest_first():
    """
    Given: Tres revocaciones y una tanda de dos
    When: Se reintenta
    Then: Se revocan las dos más antiguas; la tercera queda
    """
    uow, apple = InMemoryUnitOfWork(), AppleFalso()
    for i, token in enumerate(["vieja", "media", "nueva"]):
        await _encola(uow, token=token, creada=AHORA - timedelta(hours=3 - i))

    await _vuelta(uow, apple, tanda=2)

    assert [t for t, _ in apple.revocados] == ["vieja", "media"]
    assert len(await _cola(uow)) == 1
