"""
Errores del módulo quick_match que la API traduce a su código HTTP en un solo sitio.

La respuesta es la que daba cada ruta con su `except X: raise HTTPException(código, str(e))`:
el código de aquí y {"detail": str(e)}. Lo registra la composition root
(`src/config/codigos_de_error.py`). Un error que en alguna ruta da otro código, o un texto
propio, se sigue traduciendo en esa ruta.
"""

from fastapi import status

from src.modules.quick_match.application.exceptions import (
    FriendUserNotFoundError,
    GolfCourseNotFoundError,
    InvalidParticipantError,
    InvalidTeeSelectionError,
    NotAScorerError,
    NotAuthorizedToRemoveError,
    NotFriendsError,
    NotFromWizardError,
    NotQuickMatchCreatorError,
    NotQuickMatchParticipantError,
    PendingSettingsChangedError,
    PlayersBlockedError,
    QuickMatchIdTakenError,
    QuickMatchNotFoundError,
    QuickMatchNotSharedError,
    TargetParticipantNotFoundError,
)
from src.modules.quick_match.domain.exceptions.quick_match_violations import (
    CreatorCannotBeRemovedViolation,
    DuplicateParticipantViolation,
    HoleAlreadyScoredViolation,
    IncompleteRosterViolation,
    InvalidAllowanceViolation,
    InvalidHoleScoreViolation,
    InvalidQuickMatchStatusViolation,
    InvalidScorerConfigurationViolation,
    InvalidTeamAssignmentViolation,
    NotAssignedScorerViolation,
    NotQuickMatchParticipantViolation,
    ParticipantsWithoutTeamViolation,
    QuickMatchFullViolation,
    QuickMatchNotCompletedViolation,
    ReopenedQuickMatchCannotBeCancelledViolation,
    ReopenLimitReachedViolation,
    ReopenWindowClosedViolation,
    SlotClaimWindowClosedViolation,
    SlotNotAvailableViolation,
    SlotNotClaimedViolation,
    UnconfirmedSlotViolation,
)

CODIGOS: dict[type[Exception], int] = {
    # 400: la petición no tiene sentido para el estado o las reglas del juego
    CreatorCannotBeRemovedViolation: status.HTTP_400_BAD_REQUEST,
    InvalidHoleScoreViolation: status.HTTP_400_BAD_REQUEST,
    # 403: quien pide no puede hacerlo
    NotAScorerError: status.HTTP_403_FORBIDDEN,
    NotAssignedScorerViolation: status.HTTP_403_FORBIDDEN,
    NotAuthorizedToRemoveError: status.HTTP_403_FORBIDDEN,
    NotFriendsError: status.HTTP_403_FORBIDDEN,
    NotQuickMatchCreatorError: status.HTTP_403_FORBIDDEN,
    NotQuickMatchParticipantError: status.HTTP_403_FORBIDDEN,
    QuickMatchNotSharedError: status.HTTP_403_FORBIDDEN,
    # 404: no existe (o no se le deja ver)
    FriendUserNotFoundError: status.HTTP_404_NOT_FOUND,
    GolfCourseNotFoundError: status.HTTP_404_NOT_FOUND,
    NotQuickMatchParticipantViolation: status.HTTP_404_NOT_FOUND,
    QuickMatchNotFoundError: status.HTTP_404_NOT_FOUND,
    TargetParticipantNotFoundError: status.HTTP_404_NOT_FOUND,
    # 409: choca con lo que ya hay
    DuplicateParticipantViolation: status.HTTP_409_CONFLICT,
    InvalidQuickMatchStatusViolation: status.HTTP_409_CONFLICT,
    QuickMatchIdTakenError: status.HTTP_409_CONFLICT,
    # Iniciar la del asistente con otros ajustes (ADR-067): con su código en la raíz
    PendingSettingsChangedError: status.HTTP_409_CONFLICT,
    NotFromWizardError: status.HTTP_409_CONFLICT,
    PlayersBlockedError: status.HTTP_409_CONFLICT,
    # Reabrir (API #146): con su código en la raíz, ver CON_SU_CODIGO
    QuickMatchNotCompletedViolation: status.HTTP_409_CONFLICT,
    ReopenWindowClosedViolation: status.HTTP_409_CONFLICT,
    ReopenedQuickMatchCannotBeCancelledViolation: status.HTTP_409_CONFLICT,
    ReopenLimitReachedViolation: status.HTTP_409_CONFLICT,
    # Huecos reservados para el enlace (ADR-066): con su código en la raíz
    SlotClaimWindowClosedViolation: status.HTTP_409_CONFLICT,
    SlotNotClaimedViolation: status.HTTP_409_CONFLICT,
    # El sitio de WhatsApp del asistente (ADR-067): con su código en la raíz
    SlotNotAvailableViolation: status.HTTP_409_CONFLICT,
    UnconfirmedSlotViolation: status.HTTP_409_CONFLICT,
    # Lo de la cola de un liberado a un hoyo con golpe (ADR-066): con su código
    HoleAlreadyScoredViolation: status.HTTP_409_CONFLICT,
    # 422: datos que no se pueden procesar
    IncompleteRosterViolation: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # Alguien entró por el enlace sin equipo (ADR-066): ver CON_SU_CODIGO
    ParticipantsWithoutTeamViolation: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidAllowanceViolation: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidParticipantError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidScorerConfigurationViolation: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidTeamAssignmentViolation: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidTeeSelectionError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    QuickMatchFullViolation: status.HTTP_422_UNPROCESSABLE_CONTENT,
}

# Las que responden también con su `error_code` en la raíz, como SCORING_NOT_OPEN_YET: la
# web distingue «ya no está terminada» de «ya no se puede reabrir» (API #146)
CON_SU_CODIGO: frozenset[type[Exception]] = frozenset(
    {
        QuickMatchNotCompletedViolation,
        ReopenWindowClosedViolation,
        ReopenedQuickMatchCannotBeCancelledViolation,
        ReopenLimitReachedViolation,
        # PARTICIPANTS_WITHOUT_TEAM: la web le dice al creador que ponga los equipos
        ParticipantsWithoutTeamViolation,
        # Liberar un hueco reservado (ADR-066)
        SlotClaimWindowClosedViolation,
        SlotNotClaimedViolation,
        HoleAlreadyScoredViolation,
        # El sitio de WhatsApp del asistente (ADR-067)
        PendingSettingsChangedError,
        NotFromWizardError,
        PlayersBlockedError,
        SlotNotAvailableViolation,
        UnconfirmedSlotViolation,
    }
)
