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
    # Encolada hace una hora: pasado el rato del intento inmediato
    revocacion = RevocacionPendiente.encola(
        cifrado().cifra(token, contexto=contexto or CONTEXTO_REFRESH_TOKEN_DE_APPLE),
        SERVICES_ID,
        ahora=creada or AHORA - timedelta(hours=1),
    )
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


# Reclamar y procesar por separado (revisor M2/M3, PR 7a):
#   paso                          | resultado
#   reclama                       | las que tocan, suyas 5 min: otra vuelta no las ve
#   recién encolada (< 2 min)     | no se reclama: es del intento inmediato
#   procesa: guardar el fallo falla | ni agotada ni ERROR (no quedó guardado)
#   agotada hace > 30 días        | se purga; hace < 30 días, o sin agotar, se queda


async def test_reclama_leases_rows_so_another_round_does_not_take_them():
    """
    Given: Una revocación que toca
    When: Una vuelta la reclama y otra mira a la vez
    Then: La primera la tiene hasta dentro de 5 minutos; la segunda no ve ninguna
    """
    uow = InMemoryUnitOfWork()
    await _encola(uow)
    servicio = ReintentaLasRevocaciones(uow, AppleFalso(), cifrado(), reloj=lambda: AHORA)

    (reclamada,) = await servicio.reclama()

    assert reclamada.next_attempt_at == AHORA + timedelta(minutes=5)
    assert await servicio.reclama() == []


async def test_reclama_leaves_a_just_queued_row_to_the_immediate_attempt():
    """
    Given: Una revocación encolada hace un minuto
    When: El reintento reclama
    Then: No la toma (la está intentando quien la encoló)
    """
    uow = InMemoryUnitOfWork()
    await _encola(uow, creada=AHORA - timedelta(minutes=1))

    reclamadas = await ReintentaLasRevocaciones(
        uow, AppleFalso(), cifrado(), reloj=lambda: AHORA
    ).reclama()

    assert reclamadas == []


async def test_procesa_when_recording_the_failure_fails_logs_no_give_up(caplog):
    """
    Given: Una a un fallo de agotarse, Apple que falla y la BD que no guarda el fallo
    When: Se procesa
    Then: Ni agotada ni ERROR de abandono: no quedó guardado
    """
    from unittest.mock import AsyncMock

    uow = InMemoryUnitOfWork()
    revocacion = await _encola(uow, fallos=MAXIMO_DE_INTENTOS - 1)
    uow.apple_revocations.registra_un_fallo = AsyncMock(side_effect=RuntimeError("commit"))
    caplog.set_level(logging.WARNING)

    resumen = await ReintentaLasRevocaciones(
        uow, AppleFalso(falla_la_revocacion=True), cifrado(), reloj=lambda: AHORA
    ).procesa([revocacion])

    assert resumen.agotadas == []
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_purga_removes_only_rows_given_up_more_than_30_days_ago():
    """
    Given: Una agotada hace 31 días, otra hace 29 y una sin agotar de hace 40
    When: Se purga
    Then: Solo sale la primera
    """
    uow = InMemoryUnitOfWork()
    vieja = await _encola(uow, fallos=MAXIMO_DE_INTENTOS, ultimo=AHORA - timedelta(days=31))
    reciente = await _encola(uow, fallos=MAXIMO_DE_INTENTOS, ultimo=AHORA - timedelta(days=29))
    viva = await _encola(uow, fallos=3, ultimo=AHORA - timedelta(days=40))
    servicio = ReintentaLasRevocaciones(uow, AppleFalso(), cifrado(), reloj=lambda: AHORA)

    assert await servicio.purga_las_agotadas() == 1
    assert {r.id for r in await _cola(uow)} == {reciente.id, viva.id}
    assert vieja.id not in {r.id for r in await _cola(uow)}
    assert await servicio.cuenta_las_agotadas() == 1
