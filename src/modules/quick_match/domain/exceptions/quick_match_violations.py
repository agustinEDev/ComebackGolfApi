"""
QuickMatch-specific Business Rule Violations.

Type-safe exception subclasses para las reglas de negocio del modulo QuickMatch.
"""

from src.shared.domain.exceptions.business_rule_violation import BusinessRuleViolation


class InvalidQuickMatchStatusViolation(BusinessRuleViolation):
    """La transicion de estado solicitada no es valida para el estado actual."""

    pass


class QuickMatchFullViolation(BusinessRuleViolation):
    """La partida ya tiene el numero maximo de participantes para su formato."""

    pass


class DuplicateParticipantViolation(BusinessRuleViolation):
    """El usuario ya es participante de la partida."""

    pass


class NotQuickMatchParticipantViolation(BusinessRuleViolation):
    """El usuario no es participante de la partida."""

    pass


class InvalidTeamAssignmentViolation(BusinessRuleViolation):
    """El equipo indicado no es valido para el formato de la partida."""

    pass


class InvalidQuickMatchFormatViolation(BusinessRuleViolation):
    """match_format y scoring_format no son mutuamente excluyentes o ambos faltan."""

    pass


class InvalidAllowanceViolation(BusinessRuleViolation):
    """allowance_percentage no es uno de los valores permitidos (50-100 en incrementos de 5)."""

    pass


class IncompleteRosterViolation(BusinessRuleViolation):
    """No se puede iniciar la partida sin el numero de jugadores requerido por el formato."""

    pass


class ParticipantsWithoutTeamViolation(BusinessRuleViolation):
    """
    En una partida por parejas alguien entró con el enlace y aún no tiene equipo: hasta que
    el creador se lo ponga no se empieza (ADR-066).
    """

    error_code = "PARTICIPANTS_WITHOUT_TEAM"


class CreatorCannotBeRemovedViolation(BusinessRuleViolation):
    """El creador no puede ser eliminado como participante; debe cancelar la partida."""

    pass


class InvalidHoleScoreViolation(BusinessRuleViolation):
    """El score de hoyo indicado no es valido."""

    pass


class InvalidScorerConfigurationViolation(BusinessRuleViolation):
    """La configuracion de anotadores (scorer_ids) no es valida."""

    pass


class NotAssignedScorerViolation(BusinessRuleViolation):
    """El usuario no es el anotador asignado para registrar este score."""

    pass


class QuickMatchNotCompletedViolation(InvalidQuickMatchStatusViolation):
    """Solo una partida terminada se puede reabrir (API #146)."""

    error_code = "QUICK_MATCH_NOT_COMPLETED"


class ReopenWindowClosedViolation(BusinessRuleViolation):
    """Pasaron los 7 días desde que se terminó, o se terminó antes de guardarse cuándo."""

    error_code = "REOPEN_WINDOW_CLOSED"


class ReopenedQuickMatchCannotBeCancelledViolation(InvalidQuickMatchStatusViolation):
    """
    Una partida reabierta no se cancela (decisión del dueño, 8 dic 2026): ya se jugó, y
    cancelarla perdería sus resultados. Para devolverla, el creador la termina.
    """

    error_code = "REOPENED_QUICK_MATCH_CANNOT_BE_CANCELLED"


class ReopenLimitReachedViolation(BusinessRuleViolation):
    """Ya se reabrió las 3 veces que se puede (decisión del dueño, 8 dic 2026)."""

    error_code = "REOPEN_LIMIT_REACHED"


class SlotClaimWindowClosedViolation(BusinessRuleViolation):
    """
    Ya no se ocupa ni se libera un hueco reservado (ADR-066): cancelada, o terminada hace
    más de 48 h (`SLOT_CLAIM_WINDOW`, un plazo propio, ya no el de reabrir).
    """

    error_code = "SLOT_CLAIM_WINDOW_CLOSED"


class SlotNotAvailableViolation(BusinessRuleViolation):
    """
    Ese hueco reservado no está libre: ya lo ocupó otro, o no es un hueco (ADR-066). Quien
    ocupa lo mira antes (y responde SLOT_TAKEN por el enlace): aquí es la invariante. Al
    confirmar un sitio de WhatsApp (ADR-067), 409 con su código.
    """

    error_code = "SLOT_NOT_AVAILABLE"


class HoleAlreadyScoredViolation(BusinessRuleViolation):
    """
    Lo que esperaba en la cola de quien ocupaba un hueco ya liberado va a un hoyo que ya
    tiene golpe: no lo pisa (ADR-066). Sin datos del golpe que hay: ya no juega.
    """

    error_code = "HOLE_ALREADY_SCORED"

    def __init__(self) -> None:
        super().__init__("Ese hoyo ya tiene golpe.")


class SlotNotClaimedViolation(BusinessRuleViolation):
    """Ese participante no ocupó un hueco reservado: no hay nada que liberar (ADR-066)."""

    error_code = "SLOT_NOT_CLAIMED"


class UnconfirmedSlotViolation(BusinessRuleViolation):
    """
    Un sitio de WhatsApp preparado sigue sin nombre ni barra: no se empieza con él (ADR-067).
    La web lo borra al cerrar el formulario sin enviar.
    """

    error_code = "SLOT_NOT_CONFIRMED"
