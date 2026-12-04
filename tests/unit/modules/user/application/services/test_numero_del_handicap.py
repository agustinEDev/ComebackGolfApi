"""
El hándicap que falta en el número del icono (ADR-063, decisión del 4 dic 2026): ponerlo
o quitarlo encola un BADGE en la misma transacción; cambiar su valor no.
"""

import pytest

from src.modules.user.application.use_cases.update_user_handicap_manually_use_case import (
    UpdateUserHandicapManuallyUseCase,
)
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.aviso_push import PushKind
from src.modules.user.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)

pytestmark = pytest.mark.asyncio


class BuzonQueApunta:
    def __init__(self):
        self.avisos = []

    async def encola(self, avisos):
        self.avisos.extend(avisos)

    async def traslada_origenes(self, de_a):
        return None


async def _escena(handicap=None):
    uow = InMemoryUnitOfWork()
    user = User.create("Ana", "Pérez", "ana-hcp@example.com", "P@ssw0rd123!")
    if handicap is not None:
        user.update_handicap(handicap)
    await uow.users.save(user)
    return uow, user


@pytest.mark.parametrize(
    ("antes", "despues", "avisa"),
    [(None, 12.5, True), (12.5, None, True), (12.5, 10.1, False), (None, None, False)],
)
async def test_setting_or_removing_the_handicap_badges_only_when_the_gap_changes(
    antes, despues, avisa
):
    """
    Given: Una cuenta con o sin hándicap
    When: Se pone a mano otro valor (o ninguno)
    Then: BADGE solo si pasa de no tenerlo a tenerlo, o al revés
    """
    uow, user = await _escena(antes)
    buzon = BuzonQueApunta()

    await UpdateUserHandicapManuallyUseCase(uow, buzon).execute(user.id, despues)

    assert [(a.user_id, a.kind) for a in buzon.avisos] == (
        [(user.id, PushKind.BADGE)] if avisa else []
    )
