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
    CompetitionPendingActions,
    CompetitionPendingActionsInterface,
)
from src.modules.social.application.use_cases.publish_invite_link_joined_use_case import (
    origen_de_la_entrada,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.user.domain.value_objects.user_id import UserId


class CompetitionPendingActionsAdapter(CompetitionPendingActionsInterface):
    """El total de CountMyPendingActionsUseCase, con el correo solo si está verificado."""

    def __init__(self, use_case: CountMyPendingActionsUseCase):
        self._use_case = use_case

    async def count(
        self, user_id: UserId, email: str | None, email_verified: bool
    ) -> CompetitionPendingActions:
        contadas = await self._use_case.execute(
            CountMyPendingActionsRequestDTO(
                user_id=str(user_id.value),
                verified_email=correo_del_invitado(email, email_verified),
            )
        )
        # Los avisos de lo contado: las invitaciones por su id, la plaza por su franja, los
        # hándicaps por la competición (el origen con el que los publica
        # CompetitionActivityPublisher)
        avisos = (
            {
                (tipo, i)
                for i in contadas.invitation_ids
                for tipo in (
                    ActivityEventType.INVITED_TO_TOURNAMENT,
                    ActivityEventType.INVITATION_ACCEPTABLE_AGAIN,
                )
            }
            | {
                (ActivityEventType.PLACE_FROM_WAITING_LIST, r)
                for r in contadas.assigned_place_round_ids
            }
            | {
                (ActivityEventType.HANDICAPS_NOT_UPDATED, c)
                for c in contadas.handicaps_competition_ids_as_organizer
            }
            | {
                (ActivityEventType.RFEG_HANDICAP_NOT_FOUND, c)
                for c in contadas.handicaps_competition_ids_as_player
            }
            # Las solicitudes por el enlace, por el origen de su aviso (ADR-066)
            | {
                (ActivityEventType.INVITE_LINK_ENTRY_REQUESTED, origen_de_la_entrada(c, u))
                for c, u in contadas.enrollment_request_entries
            }
        )
        return CompetitionPendingActions(total=contadas.total, notices=frozenset(avisos))
