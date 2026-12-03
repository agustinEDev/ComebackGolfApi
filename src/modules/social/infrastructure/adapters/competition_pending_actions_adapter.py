"""Adaptador: lo que espera al jugador en las competiciones lo cuenta su módulo (ADR-063)."""

from src.modules.competition.application.dto.pending_actions_dto import (
    CountMyPendingActionsRequestDTO,
)
from src.modules.competition.application.services.correo_del_invitado import (
    correo_del_invitado,
)
from src.modules.competition.application.use_cases.count_my_pending_actions_use_case import (
    CountMyPendingActionsUseCase,
)
from src.modules.social.application.ports.pending_actions_interface import (
    CompetitionPendingActionsInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class CompetitionPendingActionsAdapter(CompetitionPendingActionsInterface):
    """El total de CountMyPendingActionsUseCase, con el correo solo si está verificado."""

    def __init__(self, use_case: CountMyPendingActionsUseCase):
        self._use_case = use_case

    async def count(self, user_id: UserId, email: str | None, email_verified: bool) -> int:
        contadas = await self._use_case.execute(
            CountMyPendingActionsRequestDTO(
                user_id=str(user_id.value),
                verified_email=correo_del_invitado(email, email_verified),
            )
        )
        return contadas.total
