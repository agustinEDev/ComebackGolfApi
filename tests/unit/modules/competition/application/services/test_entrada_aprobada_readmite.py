"""
Entrar aprobado por el organizador readmite a quien él había quitado (ADR-066).

| Caso | Situación                                         | Resultado                    |
|------|---------------------------------------------------|------------------------------|
| R1   | Acepta una invitación (la readmite el organizador)| Aprobado y sin la marca      |
| R2   | Entra con el enlace (no le readmite nadie)        | Se queda la marca            |
"""

from uuid import uuid4

import pytest

from src.modules.competition.application.services.entrada_aprobada import inscribir_aprobado
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio


async def _quitado(uow):
    torneo, juan = CompetitionId.generate(), UserId(uuid4())
    vieja = Enrollment.direct_enroll(
        id=EnrollmentId.generate(), competition_id=torneo, user_id=juan
    )
    vieja.quitar_por_el_organizador()
    async with uow:
        await uow.enrollments.add(vieja)
    return torneo, juan, vieja


@pytest.mark.parametrize(("readmite", "marcada"), [(True, False), (False, True)])
async def test_approved_entry_clears_mark_only_when_organizer_readmits(readmite, marcada):
    """
    Given: alguien quitado por el organizador
    When: vuelve a entrar aprobado, readmitido por el organizador o no
    Then: aprobado; la marca solo se va si le readmite el organizador
    """
    uow = InMemoryUnitOfWork()
    torneo, juan, vieja = await _quitado(uow)
    competicion = type("C", (), {"id": torneo})()

    async with uow:
        inscripcion = await inscribir_aprobado(
            uow, competicion, juan, vieja, None, readmite=readmite
        )

    assert inscripcion.status is EnrollmentStatus.APPROVED
    assert inscripcion.removed_by_organizer is marcada
