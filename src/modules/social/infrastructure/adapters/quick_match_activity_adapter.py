"""Adaptador: lo que una partida rapida borrada deja de tener en Actividad."""

import logging
from collections.abc import Sequence
from uuid import UUID

from src.modules.quick_match.application.ports.quick_match_activity_interface import (
    ForgottenActivity,
    QuickMatchActivityInterface,
)
from src.modules.social.application.dto.forget_slot_claims_dto import ForgetSlotClaimsRequestDTO
from src.modules.social.application.dto.withdraw_player_activity_dto import (
    WithdrawPlayerActivityRequestDTO,
)
from src.modules.social.application.use_cases.forget_quick_match_activity_use_case import (
    ForgetQuickMatchActivityUseCase,
)
from src.modules.social.application.use_cases.forget_slot_claims_use_case import (
    ForgetSlotClaimsUseCase,
)
from src.modules.social.application.use_cases.hand_over_new_course_use_case import (
    HandOverNewCourseUseCase,
)
from src.modules.social.application.use_cases.withdraw_player_quick_match_activity_use_case import (
    WithdrawPlayerQuickMatchActivityUseCase,
)
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class QuickMatchActivityAdapter(QuickMatchActivityInterface):
    """
    Une los dos modulos sin que ninguno importe al otro: `quick_match` conoce
    solo su puerto, y `social` sus dos casos de uso.

    Los dos pasos van por sesiones distintas, y no es un detalle: olvidar va por
    la sesion de la PETICION, la misma que borra la partida, y por eso deja
    pasar sus fallos; ceder el «campo nuevo» va por la sesion propia de
    Actividad, con el borrado ya guardado, y aqui se le quita cualquier fallo.
    """

    def __init__(
        self,
        forget_use_case: ForgetQuickMatchActivityUseCase,
        hand_over_use_case: HandOverNewCourseUseCase,
        withdraw_use_case: WithdrawPlayerQuickMatchActivityUseCase,
        forget_slot_claims_use_case: ForgetSlotClaimsUseCase,
    ):
        self._forget = forget_use_case
        self._hand_over = hand_over_use_case
        # Retirar lo de quien deja un hueco reservado (ADR-066), en la sesión de la petición
        self._withdraw = withdraw_use_case
        # Los avisos de huecos ocupados de una sin empezar que se borra (ADR-067)
        self._forget_slot_claims = forget_slot_claims_use_case

    async def forget(self, quick_match_id: str, player_ids: Sequence[UserId]) -> ForgottenActivity:
        borrados, con_campo_nuevo = await self._forget.execute(quick_match_id, player_ids)
        return ForgottenActivity(events=borrados, new_course_holders=tuple(con_campo_nuevo))

    async def forget_slot_claims(self, quick_match_id: str, player_ids: Sequence[UserId]) -> int:
        olvidados = await self._forget_slot_claims.execute(
            ForgetSlotClaimsRequestDTO(
                quick_match_id=UUID(quick_match_id), player_ids=[p.value for p in player_ids]
            )
        )
        return olvidados.forgotten

    async def withdraw_player(self, quick_match_id: str, player: UserId) -> bool:
        retirado = await self._withdraw.execute(
            WithdrawPlayerActivityRequestDTO(quick_match_id=quick_match_id, player_id=player.value)
        )
        return retirado.had_new_course

    async def hand_over_new_course(self, golf_course_id: str, player_ids: Sequence[UserId]) -> None:
        try:
            await self._hand_over.execute(golf_course_id, player_ids)
        except Exception:
            logger.warning(
                "Could not hand over the new course %s after deleting a quick match",
                golf_course_id,
                exc_info=True,
            )
