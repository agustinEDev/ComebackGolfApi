"""Errores de la aplicación de los enlaces de invitación (ADR-066)."""

from enum import StrEnum

from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco


class InviteLinkNotFoundError(Exception):
    """
    El enlace no existe, su token no es bueno, su destino ya no está o no es del creador
    que lo pide: el mismo 404 para todo, sin decir cuál.
    """


class MotivoNoDisponible(StrEnum):
    """Por qué no se entra con un enlace que sí existe."""

    CLOSED = "CLOSED"
    FULL = "FULL"
    REVOKED = "REVOKED"
    # El creador abre su propio enlace: ya es el dueño del destino
    OWN_LINK = "OWN_LINK"
    # Ocupar un hueco reservado (ADR-066): ya lo ocupó otro, o quien lo pide ya juega
    SLOT_TAKEN = MotivoDelHueco.SLOT_TAKEN.value
    ALREADY_PLAYING = MotivoDelHueco.ALREADY_PLAYING.value
    # Uno personal ya lo gastó otro, o su hueco ya está ocupado (ADR-067)
    ALREADY_USED = "ALREADY_USED"


class InviteLinkNotAvailableError(Exception):
    """El enlace existe pero no deja entrar, con su motivo."""

    error_code = "INVITE_LINK_NOT_AVAILABLE"

    def __init__(self, reason: MotivoNoDisponible):
        self.reason = reason
        super().__init__(f"Invite link not available: {reason}")


class GroupLinkNotSupportedError(Exception):
    """
    Una partida rápida no tiene enlace de grupo (ADR-067): cada invitado por WhatsApp tiene
    su enlace personal, el de su hueco.
    """

    error_code = "GROUP_LINK_NOT_FOR_QUICK_MATCH"


class InviteLinkApprovalNotSupportedError(Exception):
    """
    Aprobar cada entrada solo existe en el enlace de un torneo privado: `reason`
    `QUICK_MATCH` (una partida) o `PUBLIC_TOURNAMENT` (uno público).
    """

    error_code = "INVITE_LINK_APPROVAL_NOT_SUPPORTED"

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"Approval not supported: {reason}")


class InviteLinkLimitReachedError(Exception):
    """
    Ya creó (o sacó) los enlaces nuevos que caben en un día: cada uno es una fila que se
    queda. El que tiene vivo lo sigue teniendo, y anular sigue valiendo.
    """

    error_code = "INVITE_LINK_LIMIT_REACHED"
