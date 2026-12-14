"""
Los casos de uso de la puerta de un torneo privado (11 dic 2026): por el id del torneo,
de una ronda o de una inscripción, con la regla de `quien_ve_la_privada`.
"""

from datetime import date
from uuid import uuid4

import pytest

from src.modules.competition.application.dto.puerta_de_la_privada_dto import (
    VeLaCompeticionRequestDTO,
    VeLaInscripcionRequestDTO,
    VeLaRondaRequestDTO,
)
from src.modules.competition.application.use_cases.ve_la_competicion_use_case import (
    VeLaCompeticionUseCase,
)
from src.modules.competition.application.use_cases.ve_la_inscripcion_use_case import (
    VeLaInscripcionUseCase,
)
from src.modules.competition.application.use_cases.ve_la_ronda_use_case import VeLaRondaUseCase
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.entities.round import Round
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.session_type import SessionType
from src.modules.competition.infrastructure.persistence.in_memory.in_memory_unit_of_work import (
    InMemoryUnitOfWork,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.shared.domain.value_objects.match_format import MatchFormat
from tests.unit.modules.competition.application.services.test_quien_ve_la_privada import (
    ORGANIZADOR,
    YO,
    _torneo,
)

pytestmark = pytest.mark.asyncio


async def _montaje():
    uow = InMemoryUnitOfWork()
    competicion = await _torneo(uow)
    ronda = Round.create(
        competition_id=competicion.id,
        golf_course_id=GolfCourseId(uuid4()),
        round_date=date(2030, 6, 1),
        session_type=SessionType.MORNING,
        match_format=MatchFormat.SINGLES,
    )
    inscripcion = Enrollment.request(EnrollmentId.generate(), competicion.id, ORGANIZADOR)
    async with uow:
        await uow.rounds.add(ronda)
        await uow.enrollments.add(inscripcion)
    return uow, competicion, ronda, inscripcion


async def test_each_door_applies_the_private_rule_to_its_tournament():
    """
    Given: un privado del organizador, una ronda suya y una inscripción suya
    When: el organizador y un ajeno preguntan por el torneo, la ronda y la inscripción
    Then: el organizador lo ve por las tres; el ajeno, por ninguna
    """
    uow, competicion, ronda, inscripcion = await _montaje()

    async def ve(quien):
        return [
            (
                await VeLaCompeticionUseCase(uow).execute(
                    VeLaCompeticionRequestDTO(
                        viewer_id=quien.value, competition_id=competicion.id.value
                    )
                )
            ).la_ve,
            (
                await VeLaRondaUseCase(uow).execute(
                    VeLaRondaRequestDTO(viewer_id=quien.value, round_id=ronda.id.value)
                )
            ).la_ve,
            (
                await VeLaInscripcionUseCase(uow).execute(
                    VeLaInscripcionRequestDTO(
                        viewer_id=quien.value, enrollment_id=inscripcion.id.value
                    )
                )
            ).la_ve,
        ]

    assert (await ve(ORGANIZADOR), await ve(YO)) == ([True] * 3, [False] * 3)


async def test_each_door_says_no_for_a_missing_one():
    """Given ids que no existen / When se pregunta / Then no lo ve (el mismo 404)."""
    uow = InMemoryUnitOfWork()

    respuestas = [
        await VeLaCompeticionUseCase(uow).execute(
            VeLaCompeticionRequestDTO(viewer_id=ORGANIZADOR.value, competition_id=uuid4())
        ),
        await VeLaRondaUseCase(uow).execute(
            VeLaRondaRequestDTO(viewer_id=ORGANIZADOR.value, round_id=uuid4())
        ),
        await VeLaInscripcionUseCase(uow).execute(
            VeLaInscripcionRequestDTO(viewer_id=ORGANIZADOR.value, enrollment_id=uuid4())
        ),
    ]

    assert [r.la_ve for r in respuestas] == [False, False, False]
