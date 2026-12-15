"""
Caso de Uso: entrar en un torneo con el enlace personal de una invitación (ADR-067).

La invitación personal (solo con el nombre) se ata a quien entra, y se acepta con las
reglas de siempre de las invitaciones (`RespondToInvitationUseCase`): plazas, quitados y
`removed_at`, plazo, equipos formados, draft y perfil. El primero que entra se la queda.

- Antes de atarla, lo que se sabe sin aceptar: caducada o cerrada, torneo cerrado o fuera de
  plazo, ya inscrito, quitado por el organizador después de invitarle (`removed_at`) y su
  perfil (género, hándicap). Así quien no puede entrar no se queda la invitación de otro.
- Si aceptarla falla después (sin plaza, draft, equipos...), se suelta: libre otra vez.
- Una doble pulsación: la que llega tarde la encuentra aceptada por él, `already_in`; si
  la aceptó y ya no está inscrito (se fue), CLOSED.
- Por eso una personal no queda atada sin aceptar: no se acepta desde «Mis invitaciones»
  (salvo un fallo a mitad entre atarla y aceptarla, que la deja atada a él y pendiente).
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
from src.modules.competition.application.services.entrada_aprobada import (
    exigir_que_puede_entrar,
)
from src.modules.competition.application.services.equipos_formados import TeamsFormedError
from src.modules.competition.application.services.genero_obligatorio import PerfilIncompletoError
from src.modules.competition.application.services.plazo_de_inscripcion import (
    EnrollmentDeadlinePassedError,
    PlazoDeInscripcion,
)
from src.modules.competition.application.services.quien_ve_la_privada import posterior
from src.modules.competition.application.use_cases.respond_to_invitation_use_case import (
    RespondToInvitationUseCase,
)
from src.modules.competition.domain.exceptions.competition_violations import (
    CompetitionFullViolation,
    InvitationCompetitionStatusViolation,
    InvitationNoRoomViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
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
        usuarios: UserRepositoryInterface,
        plazo: PlazoDeInscripcion | None,
    ):
        self._uow = uow
        self._responder = responder
        # Lo que exige entrar (estado, plazo y perfil), mirado antes de atarla
        self._usuarios = usuarios
        self._plazo = plazo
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
        except PerfilIncompletoError:
            # Se miró antes de atarla; si cambió entre medias, tampoco se la queda
            await self._la_suelta(invitacion_id, user_id)
            raise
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
            suya = await self._uow.enrollments.find_by_user_and_competition(
                user_id, invitacion.competition_id
            )
            inscrito = suya is not None and suya.is_approved()
            if invitacion.status is InvitationStatus.ACCEPTED:
                # Ya la aceptó él: si sigue inscrito, ya está; si se fue, cerrada
                if inscrito:
                    return None
                raise InvitacionPersonalNoDisponibleError(Motivo.CLOSED)
            if not invitacion.is_open() or invitacion.is_expired():
                # Se quedó sin plaza al llenarse el torneo: FULL; las demás, cerradas
                lleno = invitacion.status is InvitationStatus.NO_ROOM
                raise InvitacionPersonalNoDisponibleError(Motivo.FULL if lleno else Motivo.CLOSED)
            quitado_antes = suya is not None and not posterior(
                invitacion.created_at, suya.removed_at
            )
            if inscrito or quitado_antes:
                # Ya juega, o el organizador le quitó después de invitar a este nombre
                raise InvitacionPersonalNoDisponibleError(Motivo.CLOSED)
            await self._exige_que_pueda_entrar(invitacion.competition_id, user_id)
            invitacion.bind_to(user_id)
            await self._uow.invitations.update(invitacion)
            # Es su invitación: cuenta en su número (la ve en «Mis invitaciones»)
            await self._buzon.encola([AvisoPush.numero(user_id)])
            return invitacion.invitee_name

    async def _exige_que_pueda_entrar(self, competition_id: CompetitionId, user_id: UserId) -> None:
        """
        El estado, el plazo y el perfil, como al aceptar, sin atar nada.

        Raises:
            InvitacionPersonalNoDisponibleError: CLOSED (cerrado, en juego o fuera de plazo)
            GenderRequiredError, HandicapRequiredError: Si le falta algo del perfil
        """
        competicion = await self._uow.competitions.find_by_id(competition_id)
        if competicion is None:
            raise InvitacionPersonalNoDisponibleError(Motivo.CLOSED)
        try:
            await exigir_que_puede_entrar(self._usuarios, self._plazo, competicion, user_id)
        except (InvitationCompetitionStatusViolation, EnrollmentDeadlinePassedError) as e:
            raise InvitacionPersonalNoDisponibleError(Motivo.CLOSED) from e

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
