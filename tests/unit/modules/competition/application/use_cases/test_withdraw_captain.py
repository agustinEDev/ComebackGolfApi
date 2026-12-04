"""
La baja de un capitán deja su puesto libre (BE #320, decidido el 22 sep).

La baja sigue funcionando como siempre: nadie queda atrapado en un torneo al
que ya no puede ir. El organizador nombra a otro antes de repartir equipos.
"""

from uuid import uuid4

import pytest

from src.modules.competition.application.dto.competition_dto import NameCaptainsRequestDTO
from src.modules.competition.application.dto.enrollment_dto import WithdrawEnrollmentRequestDTO
from src.modules.competition.application.use_cases.name_captains_use_case import (
    NameCaptainsUseCase,
)
from src.modules.competition.application.use_cases.withdraw_enrollment_use_case import (
    WithdrawEnrollmentUseCase,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.domain.value_objects.user_id import UserId
from tests.unit.modules.competition.application.use_cases.helpers import (
    USUARIOS_CON_GENERO,
    create_approved_enrollment,
    create_competition,
)

pytestmark = pytest.mark.asyncio


async def _con_capitanes():
    """Abierta con Ana, Bea y Carla; Ana y Bea capitanas."""
    uow = InMemoryUnitOfWork()
    creator_id = UserId(uuid4())
    creada = await create_competition(uow, creator_id)
    ana, bea, carla = UserId(uuid4()), UserId(uuid4()), UserId(uuid4())
    inscripciones = {
        jugador: await create_approved_enrollment(uow, creada.id, jugador)
        for jugador in (ana, bea, carla)
    }
    await NameCaptainsUseCase(uow, usuarios=USUARIOS_CON_GENERO).execute(
        NameCaptainsRequestDTO(
            competition_id=creada.id, team_a_captain_id=ana.value, team_b_captain_id=bea.value
        ),
        creator_id,
    )
    return uow, CompetitionId(creada.id), inscripciones, (ana, bea, carla)


async def _retirar(uow, inscripcion, quien):
    """Ese jugador se da de baja de su inscripción."""
    await WithdrawEnrollmentUseCase(uow).execute(
        WithdrawEnrollmentRequestDTO(enrollment_id=inscripcion.id.value), quien
    )


async def _capitanes(uow, competition_id):
    """Los dos capitanes tal como quedaron guardados."""
    async with uow:
        competicion = await uow.competitions.find_by_id(competition_id)
    return competicion.ryder_cup.team_a_captain_id, competicion.ryder_cup.team_b_captain_id


async def test_si_se_retira_la_capitana_a_su_puesto_queda_libre():
    """
    Given: Ana y Bea capitanas, sin equipos
    When: Ana se da de baja
    Then: su puesto queda libre y Bea sigue
    """
    uow, comp_id, inscripciones, (ana, bea, _) = await _con_capitanes()

    await _retirar(uow, inscripciones[ana], ana)

    assert await _capitanes(uow, comp_id) == (None, bea)


async def test_si_se_retira_la_capitana_b_su_puesto_queda_libre():
    """
    Given: Ana y Bea capitanas, sin equipos
    When: Bea se da de baja
    Then: su puesto queda libre y Ana sigue
    """
    uow, comp_id, inscripciones, (ana, bea, _) = await _con_capitanes()

    await _retirar(uow, inscripciones[bea], bea)

    assert await _capitanes(uow, comp_id) == (ana, None)


async def test_si_se_retira_otro_los_capitanes_siguen():
    """
    Given: Ana y Bea capitanas
    When: Carla se da de baja
    Then: las dos siguen de capitanas
    """
    uow, comp_id, inscripciones, (ana, bea, carla) = await _con_capitanes()

    await _retirar(uow, inscripciones[carla], carla)

    assert await _capitanes(uow, comp_id) == (ana, bea)


async def test_retirarse_bloquea_la_fila_de_la_competicion():
    """Si no, un capitán que se retira a la vez que lo nombran quedaría nombrado sin jugar."""
    uow, comp_id, inscripciones, (_, _, carla) = await _con_capitanes()
    llamadas = []
    original = uow.competitions.find_by_id_for_update

    async def espia(competition_id):
        """Anota con qué competición se pidió el bloqueo y deja hacer al original."""
        llamadas.append(competition_id)
        return await original(competition_id)

    uow.competitions.find_by_id_for_update = espia

    await _retirar(uow, inscripciones[carla], carla)

    assert llamadas == [comp_id]


async def test_withdrawing_badges_the_player_the_organizer_and_the_captains():
    """
    Given: Ana, Bea y Carla inscritas, Ana y Bea capitanas, y un buzón (ADR-063)
    When: Carla se da de baja
    Then: Se encola un BADGE, sin actor, para Carla, el organizador y las capitanas
    """
    from src.modules.user.domain.value_objects.aviso_push import PushKind

    class Buzon:
        def __init__(self):
            self.avisos = []

        async def encola(self, avisos):
            self.avisos.extend(avisos)

        async def traslada_origenes(self, de_a):
            return None

    uow, comp_id, inscripciones, (ana, bea, carla) = await _con_capitanes()
    async with uow:
        organizador = (await uow.competitions.find_by_id(comp_id)).creator_id
    buzon = Buzon()

    await WithdrawEnrollmentUseCase(uow, buzon=buzon).execute(
        WithdrawEnrollmentRequestDTO(enrollment_id=inscripciones[carla].id.value), carla
    )

    assert {a.user_id for a in buzon.avisos} == {carla, organizador, ana, bea}
    assert all(a.kind is PushKind.BADGE and a.actor_id is None for a in buzon.avisos)
