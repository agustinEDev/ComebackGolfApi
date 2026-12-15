"""Caso de Uso: Ponerle nombre y barra al sitio de un invitado por WhatsApp (ADR-067)."""

from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.quick_match.application.dto.quick_match_dto import (
    ConfirmSlotRequestDTO,
    QuickMatchResponseDTO,
)
from src.modules.quick_match.application.exceptions import (
    InvalidParticipantError,
    NotFromWizardError,
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.application.services.roster_checks import check_tee_of_match
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.gender import Gender


class ConfirmSlotUseCase:
    """
    Al «Añadir y enviar», el sitio preparado recibe su nombre, apellidos (opcionales) y
    barra (obligatoria, del campo de la partida): desde entonces su enlace vale. También
    corrige un hueco libre ya confirmado. Solo el creador, sin empezar y en la del asistente.
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
    ):
        self._uow = uow
        self._user_uow = user_uow
        self._golf_course_uow = golf_course_uow

    async def execute(self, request: ConfirmSlotRequestDTO) -> QuickMatchResponseDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si la partida no existe
            NotQuickMatchCreatorError: Si no es su creador
            NotFromWizardError: Si no es la que guardó el asistente
            InvalidTeeSelectionError: Si el campo no tiene esa barra
            InvalidQuickMatchStatusViolation: Si ya empezó
            SlotNotAvailableViolation: Si no es un hueco libre
            QuickMatchFullViolation: Si su equipo nuevo está lleno
            InvalidParticipantError: Si el nombre se queda vacío al limpiarlo
        """
        requester_id = UserId(request.requester_id)
        quick_match_id = QuickMatchId(request.quick_match_id)
        barra = (
            TeeColor(request.tee_color),
            Gender(request.tee_gender) if request.tee_gender else None,
        )
        # Antes de bloquear: el campo, en su propia lectura (ver `check_tee_of_match`)
        await check_tee_of_match(
            self._uow, self._golf_course_uow, quick_match_id, requester_id, barra
        )
        async with self._uow:
            quick_match = await self._uow.quick_matches.find_by_id_for_update(quick_match_id)
            if quick_match is None:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
            if quick_match.creator_id != requester_id:
                raise NotQuickMatchCreatorError("Only the quick match creator can name slots.")
            if not quick_match.from_wizard:
                # Como prepararlo: solo en la del asistente (no lo usa nada más)
                raise NotFromWizardError("Only the wizard's pending match takes WhatsApp slots.")
            try:
                quick_match.confirm_slot(
                    ParticipantId(request.participant_id),
                    request.first_name,
                    request.last_name,
                    barra[0],
                    barra[1],
                    team=request.team,
                )
            except ValueError as e:
                # Un nombre que solo eran etiquetas: 422, no un 500
                raise InvalidParticipantError(str(e)) from e
            await self._uow.quick_matches.update(quick_match)

        return await QuickMatchDTOMapper.to_response_dto(
            quick_match, self._user_uow, requester_id=requester_id
        )
