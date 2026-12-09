"""
El «campo nuevo» de una partida reabierta (API #146, decisión 5; /code-review).

| Caso | Situación                                                        | Resultado        |
|------|------------------------------------------------------------------|------------------|
| N3   | A se termina (campo nuevo de A); se reabre; B, en el mismo campo  | B lo recibe      |
|      | y jugada después, se termina mientras A sigue en juego            |                  |
| N3   | El cierre automático termina A muy tarde (más de 2 días)          | A lo recupera y  |
|      |                                                                  | a B se le retira |

Con las piezas de verdad: historial, publicador de logros y `keep_only_the_oldest`.
"""

from datetime import timedelta

import pytest

from src.modules.quick_match.application.use_cases.close_expired_quick_matches_use_case import (
    CloseExpiredQuickMatchesUseCase,
)
from src.modules.social.application.dto.quick_match_reopening_dto import (
    ReopenQuickMatchActivityRequestDTO,
)
from src.modules.social.application.use_cases.reopen_quick_match_activity_use_case import (
    ReopenQuickMatchActivityUseCase,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.infrastructure.adapters.quick_match_achievements_publisher import (
    QuickMatchAchievementsPublisher,
)
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS
from tests.unit.modules.social.application.use_cases.test_exclusive_dated_achievements import (
    _a_las,
    _escena,
    _id,
)
from tests.unit.modules.social.stroke_play_world import DIA

pytestmark = pytest.mark.asyncio

T = ActivityEventType


async def test_n3_the_reopened_match_gets_its_new_course_back_even_closed_late():
    e = await _escena()
    a = await e.rapida(_a_las(DIA, 9))
    await e.publicar_rapida(a)
    assert await e.de(T.NEW_COURSE) == [_id(a)]

    # Se reabre: lo suyo sale de Actividad, también su «campo nuevo» (no se cede)
    reabierta = _a_las(DIA, 12)
    a._finished_at = _a_las(DIA, 11)
    a.reopen(reabierta)
    await ReopenQuickMatchActivityUseCase(e.social, SIN_AVISOS).execute(
        ReopenQuickMatchActivityRequestDTO(
            quick_match_id=_id(a),
            golf_course_id=str(e.course.id.value),
            creator_id=e.ana.id.value,
            reopened_at=reabierta,
            players=[e.ana.id.value],
        )
    )
    assert await e.de(T.NEW_COURSE) == []

    # B, en el mismo campo y después: con A en juego, el campo lo estrena B
    b = await e.rapida(_a_las(DIA, 15))
    await e.publicar_rapida(b)
    assert await e.de(T.NEW_COURSE) == [_id(b)]

    # El cierre automático termina A mucho después de su plazo: se publica igual
    resumen = await CloseExpiredQuickMatchesUseCase(
        e.qm,
        e.world.golf,
        QuickMatchAchievementsPublisher(e.rapidas()),
        reloj=lambda: reabierta + timedelta(days=30),
    ).execute()

    assert (resumen.completed, resumen.published) == (1, 1)
    assert await e.de(T.NEW_COURSE) == [_id(a)]
