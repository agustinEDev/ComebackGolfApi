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


async def test_every_handicap_path_badges_when_the_missing_one_is_set():
    """
    Given: Cuatro cuentas sin hándicap
    When: Se lo pone la RFEG (al pedirlo, al refrescarlo, en lote) o un admin
    Then: Cada camino encola el BADGE de su cuenta, en su transacción
    """
    from unittest.mock import AsyncMock, Mock

    from src.modules.user.application.dto.admin_dto import AdminUpdateUserRequestDTO
    from src.modules.user.application.dto.user_dto import RefreshOwnHandicapRequestDTO
    from src.modules.user.application.use_cases.admin_update_user_use_case import (
        AdminUpdateUserUseCase,
    )
    from src.modules.user.application.use_cases.refresh_own_handicap_use_case import (
        RefreshOwnHandicapUseCase,
    )
    from src.modules.user.application.use_cases.update_multiple_handicaps_use_case import (
        UpdateMultipleHandicapsUseCase,
    )
    from src.modules.user.application.use_cases.update_user_handicap_use_case import (
        UpdateUserHandicapUseCase,
    )
    from tests.fakes.mock_handicap_service import MockHandicapService

    rfeg = MockHandicapService(default=12.5)

    async def una_cuenta(email, pais=None):
        uow = InMemoryUnitOfWork()
        user = User.create("Ana", "Pérez", email, "P@ssw0rd123!", country_code_str=pais)
        await uow.users.save(user)
        return uow, user, BuzonQueApunta()

    uow, user, buzon = await una_cuenta("rfeg@example.com")
    await UpdateUserHandicapUseCase(uow, rfeg, buzon=buzon).execute(user.id)
    pedido = buzon.avisos

    uow, user, buzon = await una_cuenta("refresca@example.com", "ES")
    await RefreshOwnHandicapUseCase(uow, rfeg, buzon=buzon).execute(
        RefreshOwnHandicapRequestDTO(user_id=user.id.value)
    )
    refrescado = buzon.avisos

    uow, user, buzon = await una_cuenta("lote@example.com")
    await UpdateMultipleHandicapsUseCase(uow, rfeg, buzon=buzon).execute([user.id])
    en_lote = buzon.avisos

    uow, user, buzon = await una_cuenta("admin@example.com")
    await AdminUpdateUserUseCase(
        uow, email_service=AsyncMock(), security_audit=Mock(), buzon=buzon
    ).execute(
        str(user.id.value), AdminUpdateUserRequestDTO(handicap=12.5), actor_user_id="admin-id"
    )
    del_admin = buzon.avisos

    for avisos in (pedido, refrescado, en_lote, del_admin):
        assert [a.kind for a in avisos] == [PushKind.BADGE]


async def test_bulk_update_enqueues_once_after_asking_the_rfeg_for_everyone():
    """
    Given: Tres cuentas sin hándicap y la RFEG que las encuentra
    When: Se actualizan en lote
    Then: Un solo encolado, con los tres BADGE, y después de la última consulta a la RFEG
          (nada de la cola queda bloqueado mientras se espera a la red)
    """
    from src.modules.user.application.use_cases.update_multiple_handicaps_use_case import (
        UpdateMultipleHandicapsUseCase,
    )
    from src.modules.user.domain.services.handicap_service import HandicapService

    orden: list[str] = []

    class Rfeg(HandicapService):
        async def search_handicap(self, full_name):
            orden.append("rfeg")
            return 10.0

    class Buzon(BuzonQueApunta):
        async def encola(self, avisos):
            orden.append("encola")
            await super().encola(avisos)

    uow = InMemoryUnitOfWork()
    usuarios = [
        User.create("Ana", f"P{i}", f"lote{i}@example.com", "P@ssw0rd123!") for i in range(3)
    ]
    for usuario in usuarios:
        await uow.users.save(usuario)
    buzon = Buzon()

    await UpdateMultipleHandicapsUseCase(uow, Rfeg(), buzon=buzon).execute([u.id for u in usuarios])

    assert orden == ["rfeg", "rfeg", "rfeg", "encola"]
    assert {a.user_id for a in buzon.avisos} == {u.id for u in usuarios}


async def test_refresh_decides_the_gap_from_the_row_it_locks_to_write():
    """
    Given: Una cuenta sin hándicap que, mientras se pregunta a la RFEG, recibe uno a mano
    When: La RFEG contesta y se guarda su valor
    Then: Se guarda sobre la fila releída con bloqueo: ya tenía hándicap, así que el hueco
          no cambia y no hay BADGE (con la lectura de antes, sí lo habría)
    """
    import copy
    from unittest.mock import AsyncMock, MagicMock

    from src.modules.user.application.dto.user_dto import RefreshOwnHandicapRequestDTO
    from src.modules.user.application.use_cases.refresh_own_handicap_use_case import (
        RefreshOwnHandicapUseCase,
    )

    uow = InMemoryUnitOfWork()
    user = User.create("Ana", "Pérez", "carrera@example.com", "P@ssw0rd123!", country_code_str="ES")
    await uow.users.save(user)

    async def la_rfeg_tarda(_nombre):
        a_mano = copy.deepcopy(await uow.users.find_by_id(user.id))
        a_mano.update_handicap(8.0)
        await uow.users.save(a_mano)
        return 10.0

    rfeg = MagicMock()
    rfeg.search_handicap = AsyncMock(side_effect=la_rfeg_tarda)
    buzon = BuzonQueApunta()

    await RefreshOwnHandicapUseCase(uow, rfeg, buzon=buzon).execute(
        RefreshOwnHandicapRequestDTO(user_id=user.id.value)
    )

    assert buzon.avisos == []
    assert (await uow.users.find_by_id(user.id)).handicap.value == 10.0
