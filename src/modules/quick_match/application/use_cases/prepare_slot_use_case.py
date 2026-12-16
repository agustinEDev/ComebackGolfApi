"""Caso de Uso: Preparar el sitio de un invitado por WhatsApp en el asistente (ADR-067)."""

from src.modules.quick_match.application.dto.quick_match_dto import (
    PrepareSlotRequestDTO,
    PrepareSlotResponseDTO,
)
from src.modules.quick_match.application.exceptions import (
    NotFromWizardError,
    NotQuickMatchCreatorError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.mappers.quick_match_mapper import QuickMatchDTOMapper
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    DuplicateParticipantViolation,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class PrepareSlotUseCase:
    """
    Al abrir el formulario «Añadir por WhatsApp», la web guarda un sitio sin nombre ni barra
    con el id que ella genera, y pide su enlace personal (`POST /invite-links`): al pulsar
    «Añadir y enviar» ya lo tiene, y WhatsApp se abre en ese mismo toque. El enlace no vale
    hasta confirmar el sitio (`ConfirmSlotUseCase`); cerrar el formulario lo quita (quitar un
    hueco anula su enlace). Solo el creador, sin empezar. Un reintento con el mismo id
    devuelve la partida sin crear otro.
    """

    def __init__(self, uow: QuickMatchUnitOfWorkInterface, user_uow: UserUnitOfWorkInterface):
        self._uow = uow
        self._user_uow = user_uow

    async def execute(self, request: PrepareSlotRequestDTO) -> PrepareSlotResponseDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si la partida no existe
            NotQuickMatchCreatorError: Si no es su creador
            NotFromWizardError: Si no es la que guardó el asistente
            InvalidQuickMatchStatusViolation: Si ya empezó
            QuickMatchFullViolation: Sin plaza (o su equipo, lleno)
            DuplicateParticipantViolation: Si ese id ya es otro participante, o una cuenta
        """
        requester_id = UserId(request.requester_id)
        sitio = ParticipantId(request.participant_id)
        # El id de un sitio no puede ser el de una cuenta: quien la tiene entraría con él (el
        # participante de una cuenta es su id). Sin abrir la unidad de usuarios: solo lee
        if await self._user_uow.users.find_by_id(UserId(request.participant_id)) is not None:
            raise DuplicateParticipantViolation(f"{sitio} is already taken.")
        async with self._uow:
            quick_match = await self._uow.quick_matches.find_by_id_for_update(
                QuickMatchId(request.quick_match_id)
            )
            if quick_match is None:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
            if quick_match.creator_id != requester_id:
                raise NotQuickMatchCreatorError("Only the quick match creator can add slots.")
            if not quick_match.from_wizard:
                # Solo en la del asistente: es la que se borra sola y no sale en «Mis partidas»
                raise NotFromWizardError("Only the wizard's pending match takes WhatsApp slots.")
            ya = quick_match.find_participant(sitio)
            # Un reintento: el mismo sitio, preparado (o ya confirmado), no se toca; tampoco
            # uno tardío de un sitio quitado (se cerró el formulario) o ya ocupado: no revive
            reintento = (ya is not None and ya.is_open_slot) or _ya_fue(quick_match, sitio)
            if not reintento:
                quick_match.prepare_slot(sitio, request.team)
                await self._uow.quick_matches.update(quick_match)

        return PrepareSlotResponseDTO(
            quick_match=await QuickMatchDTOMapper.to_response_dto(
                quick_match, self._user_uow, requester_id=requester_id
            ),
            created=not reintento,
        )


def _ya_fue(partida: QuickMatch, sitio: ParticipantId) -> bool:
    """Si ese sitio ya existió y se fue: lo quitó el creador, o lo ocupó alguien."""
    return partida.was_removed_by_creator(sitio) or partida.claimer_of_slot(sitio) is not None
