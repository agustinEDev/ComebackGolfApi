"""
Si una invitación pendiente impide mandar otra (release social 2, 27 oct 2026).

Una pendiente que ya caducó sin que nadie la abriera sigue constando PENDING:
solo pasa a EXPIRED al leerla. Al invitar se lee aquí, y si ya caducó se da por
caducada y deja mandar la nueva, en vez de contestar «ya hay una pendiente». Lo mismo
una de antes de que el organizador le quitara o rechazara: se retira (ADR-066).
"""

from src.modules.competition.application.services.quien_ve_la_privada import posterior
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.exceptions.competition_violations import (
    InvitationOnHoldExistsViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
from src.modules.user.domain.value_objects.user_id import UserId


async def pendiente_vigente(
    uow: CompetitionUnitOfWorkInterface,
    email: str,
    competition_id: CompetitionId,
    user_id: UserId | None = None,
) -> tuple[Invitation | None, Invitation | None]:
    """
    La invitación viva que impide mandar otra a ese correo: pendiente, o en espera
    de que se reabra (revisión, 15 nov 2026: abierta a la vez que se cerraba).

    Args:
        uow: La unidad de trabajo de la petición
        email: El correo al que se invita
        competition_id: La competición
        user_id: Su cuenta, si la tiene: una pendiente de antes de que el organizador le
            quitara o rechazara ya no vale (ADR-066), y no impide invitarle otra vez

    Raises:
        InvitationOnHoldExistsViolation: Si la que tiene está en espera

    Returns:
        (la pendiente aún vigente, la que acaba de cerrarse: EXPIRED, o CANCELLED si era
        de antes de una baja): como mucho una de las dos. La cerrada, para retirar su
        aviso al guardar, como al caducar leyendo la lista (CodeRabbit)
    """
    pendiente = await uow.invitations.find_pending_by_email_and_competition(email, competition_id)
    if pendiente is None:
        # Sin bloquear sus filas: la de la competición ya pone en fila a quien invita
        if await uow.invitations.find_by_email_competition_and_status(
            email, competition_id, InvitationStatus.ON_HOLD
        ):
            raise InvitationOnHoldExistsViolation()
        return None, None
    pendiente.check_expiration()
    if pendiente.is_pending() and await _superada(uow, pendiente, user_id):
        pendiente.cancel()
    if pendiente.is_pending():
        return pendiente, None
    await uow.invitations.update(pendiente)
    return None, pendiente


async def _superada(
    uow: CompetitionUnitOfWorkInterface, pendiente: Invitation, user_id: UserId | None
) -> bool:
    """Si el organizador le quitó o rechazó después de mandarla (`removed_at`, ADR-066)."""
    if user_id is None:
        return False
    suya = await uow.enrollments.find_by_user_and_competition(user_id, pendiente.competition_id)
    return suya is not None and not posterior(pendiente.created_at, suya.removed_at)
