"""
Caso de Uso: entrar en un torneo con el enlace personal de una invitación (ADR-067).

La invitación personal (solo con el nombre) se ata a quien entra, y se acepta con las
reglas de siempre de las invitaciones (`RespondToInvitationUseCase`): plazas, quitados y
`removed_at`, plazo, equipos formados, draft y perfil. El primero que entra se la queda.

- Si aceptarla falla por algo de quien entra o del torneo (ya inscrito, plazo, draft,
  equipos, sin plaza...), se suelta: vuelve a estar libre para el invitado de verdad.
- Si falla por su perfil (género, hándicap), queda atada a él y pendiente: es su
  invitación, la ve en «Mis invitaciones» con sus avisos y su número de siempre, y la
  acepta de ahí o con el mismo enlace.
- Una doble pulsación: la que llega tarde la encuentra aceptada por él, `already_in`.
"""

import logging

from src.modules.competition.application.dto.invitation_dto import (
    ClaimPersonalInvitationRequestDTO,
    ClaimPersonalInvitationResponseDTO,
    RespondInvitationRequestDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    InvitacionPersonalNoDisponibleError,
    InvitationNotFoundError,
    MotivoDeLaInvitacionPersonal,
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
    InvitationNoRoomViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.exceptions.business_rule_violation import BusinessRuleViolation

logger = logging.getLogger(__name__)

Motivo = MotivoDeLaInvitacionPersonal
# Lo que no deja aceptarla: sin plaza, FULL; lo demás de la aplicación, cerrada
_SIN_PLAZA = (InvitationNoRoomViolation, CompetitionFullViolation)
_CERRADA = (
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
    - Si no, se ata a él (con su fila bloqueada, y cuenta en su número) y se acepta; lo que
      no la deja aceptar la suelta y da FULL o CLOSED (una regla del dominio que no se
      espera, también CLOSED, apuntada); el perfil incompleto pasa tal cual, atada.
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        responder: RespondToInvitationUseCase,
        buzon: IBuzonDeAvisos,
    ):
        self._uow = uow
        self._responder = responder
        # El número del icono de quien la tiene atada (ADR-063)
        self._buzon = buzon

    async def execute(
        self, request: ClaimPersonalInvitationRequestDTO
    ) -> ClaimPersonalInvitationResponseDTO:
        """
        Raises:
            InvitacionPersonalNoDisponibleError: CLOSED, FULL o TAKEN
            GenderRequiredError, HandicapRequiredError: Si le falta algo del perfil
        """
        user_id = UserId(request.user_id)
        invitacion_id = InvitationId(request.invitation_id)
        nombre = await self._la_ata(request, user_id, invitacion_id)
        if nombre is None:
            return ClaimPersonalInvitationResponseDTO(already_in=True)
        try:
            await self._responder.execute(
                RespondInvitationRequestDTO(
                    invitation_id=request.invitation_id, user_id=request.user_id, action="ACCEPT"
                )
            )
        except _SIN_PLAZA as e:
            await self._la_suelta(invitacion_id, user_id)
            raise InvitacionPersonalNoDisponibleError(Motivo.FULL) from e
        except (*_CERRADA, BusinessRuleViolation) as e:
            # Una doble pulsación: la otra ya la aceptó por él
            if await self._aceptada_por(invitacion_id, user_id):
                return ClaimPersonalInvitationResponseDTO(already_in=True, invitee_name=nombre)
            if not isinstance(e, _CERRADA):
                logger.warning(
                    "Personal invitation %s could not be accepted: %s",
                    invitacion_id.value,
                    type(e).__name__,
                )
            await self._la_suelta(invitacion_id, user_id)
            raise InvitacionPersonalNoDisponibleError(Motivo.CLOSED) from e
        if request.invite_link_id is not None:
            await self._recuerda_el_enlace(request, user_id)
        return ClaimPersonalInvitationResponseDTO(already_in=False, invitee_name=nombre)

    async def _la_ata(
        self,
        request: ClaimPersonalInvitationRequestDTO,
        user_id: UserId,
        invitacion_id: InvitationId,
    ) -> str | None:
        """
        La ata a quien entra, con su fila bloqueada; devuelve su nombre, o None si ya la
        había aceptado él.

        Raises:
            InvitacionPersonalNoDisponibleError: CLOSED, FULL (se quedó sin plaza) o TAKEN
        """
        async with self._uow:
            invitacion = await self._uow.invitations.find_by_id_for_update(invitacion_id)
            if (
                invitacion is None
                or invitacion.competition_id != CompetitionId(request.competition_id)
                or not invitacion.is_personal
            ):
                raise InvitacionPersonalNoDisponibleError(Motivo.CLOSED)
            if invitacion.invitee_user_id is not None and not invitacion.is_for_user(user_id):
                raise InvitacionPersonalNoDisponibleError(Motivo.TAKEN)
            if invitacion.status is InvitationStatus.ACCEPTED:
                return None
            if not invitacion.is_open():
                # Se quedó sin plaza al llenarse el torneo: FULL; las demás, cerradas
                lleno = invitacion.status is InvitationStatus.NO_ROOM
                raise InvitacionPersonalNoDisponibleError(Motivo.FULL if lleno else Motivo.CLOSED)
            invitacion.bind_to(user_id)
            await self._uow.invitations.update(invitacion)
            # Es su invitación: cuenta en su número (la ve en «Mis invitaciones»)
            await self._buzon.encola([AvisoPush.numero(user_id)])
            return invitacion.invitee_name

    async def _la_suelta(self, invitacion_id: InvitationId, user_id: UserId) -> None:
        """No pudo entrar: libre otra vez para el invitado de verdad, y fuera de su número."""
        async with self._uow:
            invitacion = await self._uow.invitations.find_by_id_for_update(invitacion_id)
            if invitacion is not None and invitacion.is_for_user(user_id):
                invitacion.unbind_from(user_id)
                await self._uow.invitations.update(invitacion)
                await self._buzon.encola([AvisoPush.numero(user_id)])

    async def _aceptada_por(self, invitacion_id: InvitationId, user_id: UserId) -> bool:
        async with self._uow:
            invitacion = await self._uow.invitations.find_by_id(invitacion_id)
        return (
            invitacion is not None
            and invitacion.status is InvitationStatus.ACCEPTED
            and invitacion.is_for_user(user_id)
        )

    async def _recuerda_el_enlace(
        self, request: ClaimPersonalInvitationRequestDTO, user_id: UserId
    ) -> None:
        """Su inscripción recuerda por qué enlace entró (ADR-066, ADR-067)."""
        async with self._uow:
            inscripcion = await self._uow.enrollments.find_by_user_and_competition(
                user_id, CompetitionId(request.competition_id)
            )
            if inscripcion is not None and request.invite_link_id is not None:
                inscripcion.recuerda_el_enlace(request.invite_link_id)
                await self._uow.enrollments.update(inscripcion)
