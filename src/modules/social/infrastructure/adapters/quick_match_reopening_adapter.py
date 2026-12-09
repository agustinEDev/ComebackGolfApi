"""Adaptador: lo que Actividad hace cuando se reabre una partida rápida (API #146)."""

from src.modules.quick_match.application.ports.quick_match_reopening_interface import (
    QuickMatchReopeningInterface,
    ReopenedQuickMatch,
)
from src.modules.social.application.dto.quick_match_reopening_dto import (
    ReopenQuickMatchActivityRequestDTO,
)
from src.modules.social.application.use_cases.reopen_quick_match_activity_use_case import (
    ReopenQuickMatchActivityUseCase,
)


class QuickMatchReopeningAdapter(QuickMatchReopeningInterface):
    """
    Une los dos módulos sin que ninguno importe al otro. Va por la sesión de la
    PETICIÓN, la misma que reabre la partida: deja pasar sus fallos y, si falla, la
    partida no se reabre.
    """

    def __init__(self, use_case: ReopenQuickMatchActivityUseCase):
        self._use_case = use_case

    async def reopened(self, reopened: ReopenedQuickMatch) -> None:
        await self._use_case.execute(
            ReopenQuickMatchActivityRequestDTO(
                quick_match_id=reopened.quick_match_id,
                golf_course_id=reopened.golf_course_id,
                course_name=reopened.course_name,
                creator_id=reopened.creator_id.value,
                creator_name=reopened.creator_name,
                reopened_at=reopened.reopened_at,
                players=[p.value for p in reopened.players],
                notified=[n.value for n in reopened.notified],
            )
        )
