"""
Caso de Uso: entrar en un torneo con el enlace personal de una invitación (ADR-067).

La invitación personal (solo con el nombre) se ata a quien entra, y la acepta con las
reglas de siempre de las invitaciones (`RespondToInvitationUseCase`): plazas, quitados y
`removed_at`, plazo, equipos formados, draft y perfil. El primero que entra se la queda:
con ella atada a otro, ya está usada. Si aceptar falla (le falta el género, por ejemplo),
queda atada a él y pendiente: la acepta luego desde la app, o con el mismo enlace.
"""

from src.modules.competition.application.dto.invitation_dto import (
    ClaimPersonalInvitationRequestDTO,
    ClaimPersonalInvitationResponseDTO,
    RespondInvitationRequestDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    InvitacionPersonalNoDisponibleError,
    InvitationNotFoundError,
)
from src.modules.competition.application.services.baja_de_la_competicion import (
    DraftInProgressError,
)
from src.modules.competition.application.services.equipos_formados import TeamsFormedError
from src.modules.competition.application.services.plazo_de_inscripcion import (
    EnrollmentDeadlinePassedError,
)
from src.modules.competition.application.use_cases.respond_to_invitation_use_case import (
    RespondToInvitationUseCase,
)
from src.modules.competition.domain.exceptions.competition_violations import (
    CompetitionFullViolation,
    InvalidInvitationStatusViolation,
    InvitationCompetitionStatusViolation,
    InvitationExpiredViolation,
    InvitationNoRoomViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada

# Lo que no deja aceptarla: sin plaza, FULL; lo demás, cerrada (sin decir por qué)
_SIN_PLAZA = (InvitationNoRoomViolation, CompetitionFullViolation)
_CERRADA = (
    InvalidInvitationStatusViolation,
    InvitationExpiredViolation,
    InvitationCompetitionStatusViolation,
    EnrollmentDeadlinePassedError,
    DraftInProgressError,
    TeamsFormedError,
    InvitationNotFoundError,
    CompetitionNotFoundError,
)


class ClaimPersonalInvitationUseCase:
    """
    - De otro torneo, no personal o ya cerrada: CLOSED. Atada a otra cuenta: TAKEN.
    - Ya la aceptó él: `already_in`.
    - Si no, se ata a él (con su fila bloqueada) y se acepta: sin plaza, FULL; lo que la
      cierra, CLOSED; el perfil incompleto pasa tal cual.
    """

    def __init__(self, uow: CompetitionUnitOfWorkInterface, responder: RespondToInvitationUseCase):
        self._uow = uow
        self._responder = responder

    async def execute(
        self, request: ClaimPersonalInvitationRequestDTO
    ) -> ClaimPersonalInvitationResponseDTO:
        """
        Raises:
            InvitacionPersonalNoDisponibleError: CLOSED, FULL o TAKEN
            GenderRequiredError, HandicapRequiredError: Si le falta algo del perfil
        """
        user_id = UserId(request.user_id)
        async with self._uow:
            invitacion = await self._uow.invitations.find_by_id_for_update(
                InvitationId(request.invitation_id)
            )
            if (
                invitacion is None
                or invitacion.competition_id != CompetitionId(request.competition_id)
                or not invitacion.is_personal
            ):
                raise InvitacionPersonalNoDisponibleError("CLOSED")
            if invitacion.invitee_user_id is not None and not invitacion.is_for_user(user_id):
                raise InvitacionPersonalNoDisponibleError("TAKEN")
            nombre = invitacion.invitee_name
            if invitacion.status is InvitationStatus.ACCEPTED:
                return ClaimPersonalInvitationResponseDTO(already_in=True, invitee_name=nombre)
            if not invitacion.is_open():
                # Se quedó sin plaza al llenarse el torneo: FULL; las demás, cerradas
                lleno = invitacion.status is InvitationStatus.NO_ROOM
                raise InvitacionPersonalNoDisponibleError(
                    (EstadoDeLaEntrada.FULL if lleno else EstadoDeLaEntrada.CLOSED).value
                )
            invitacion.bind_to(user_id)
            await self._uow.invitations.update(invitacion)

        try:
            await self._responder.execute(
                RespondInvitationRequestDTO(
                    invitation_id=request.invitation_id, user_id=request.user_id, action="ACCEPT"
                )
            )
        except _SIN_PLAZA as e:
            raise InvitacionPersonalNoDisponibleError(EstadoDeLaEntrada.FULL.value) from e
        except _CERRADA as e:
            raise InvitacionPersonalNoDisponibleError(EstadoDeLaEntrada.CLOSED.value) from e
        return ClaimPersonalInvitationResponseDTO(already_in=False, invitee_name=nombre)
