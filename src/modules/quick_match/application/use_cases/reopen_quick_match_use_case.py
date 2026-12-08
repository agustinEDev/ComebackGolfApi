"""Caso de Uso: el creador reabre una partida rápida terminada (API #146, ADR-065)."""

from collections.abc import Callable
from datetime import datetime

from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.quick_match.application.dto.quick_match_dto import (
    QuickMatchResponseDTO,
    ReopenQuickMatchRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.application.ports.quick_match_reopening_interface import (
    QuickMatchReopeningInterface,
    ReopenedQuickMatch,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class ReopenQuickMatchUseCase:
    """
    El creador vuelve a poner en juego una partida terminada, durante 7 días desde su
    último fin (decisiones del dueño, 8 dic 2026).

    Todo en UNA transacción, con la partida bloqueada (el cierre automático y los
    publicadores también la escriben): reabrirla, retirar de Actividad cómo acabó y
    sus logros, avisar a los demás jugadores y encolar los avisos al móvil. Si algo
    falla, no se reabre.
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
        activity: QuickMatchReopeningInterface,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._user_uow = user_uow
        self._golf_course_uow = golf_course_uow
        self._activity = activity
        self._reloj = reloj

    async def execute(self, request: ReopenQuickMatchRequestDTO) -> QuickMatchResponseDTO:
        requester_id = UserId(request.requester_id)

        async with self._uow:
            quick_match = await self._uow.quick_matches.find_by_id_for_update(
                QuickMatchId(request.quick_match_id)
            )
            yo = ParticipantId(requester_id.value)
            # A quien no es de la partida, y a quien la tiró a su papelera (para él ya no
            # existe), lo mismo que si no existiera
            if (
                quick_match is None
                or not quick_match.is_participant(yo)
                or quick_match.is_hidden_for(yo)
            ):
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
            if quick_match.creator_id != requester_id:
                raise NotQuickMatchCreatorError("Only the creator can reopen the quick match.")

            # La hora, con la fila ya bloqueada: si la ventana se cierra mientras se espera
            # el candado, no se reabre. La misma para todo lo que sigue (CodeRabbit)
            ahora = self._reloj()
            quick_match.reopen(ahora)
            await self._uow.quick_matches.update(quick_match)

            # Sin abrir sus unidades de trabajo: comparten sesión con la de la partida, y
            # al cerrarse confirmarían a media transacción
            usuarios = await self._jugadores(quick_match)
            campo = await self._golf_course_uow.golf_courses.find_by_id(quick_match.golf_course_id)
            await self._activity.reopened(
                self._reabierta(quick_match, usuarios, campo.name if campo else None, ahora)
            )

        return await QuickMatchDTOMapper.to_response_dto(
            quick_match, self._user_uow, usuarios, requester_id=requester_id, now=ahora
        )

    async def _jugadores(self, quick_match: QuickMatch) -> dict[UserId, User]:
        ids = [p.user_id for p in quick_match.participants if p.user_id is not None]
        return {u.id: u for u in await self._user_uow.users.find_by_ids(ids)}

    @staticmethod
    def _reabierta(
        quick_match: QuickMatch,
        usuarios: dict[UserId, User],
        course_name: str | None,
        ahora: datetime,
    ) -> ReopenedQuickMatch:
        """A quién retirar lo publicado (todos con cuenta) y a quién avisar."""
        jugadores = tuple(p.user_id for p in quick_match.participants if p.user_id is not None)
        avisados = tuple(
            p.user_id
            for p in quick_match.participants
            if p.user_id is not None
            and p.user_id != quick_match.creator_id
            and not quick_match.is_hidden_for(p.participant_id)
            and (usuario := usuarios.get(p.user_id)) is not None
            and usuario.is_active
            and not usuario.is_anonymized
        )
        creador = usuarios.get(quick_match.creator_id)
        return ReopenedQuickMatch(
            quick_match_id=str(quick_match.id.value),
            golf_course_id=str(quick_match.golf_course_id.value),
            course_name=course_name,
            creator_id=quick_match.creator_id,
            creator_name=creador.display_name if creador else None,
            reopened_at=ahora,
            players=jugadores,
            notified=avisados,
        )
