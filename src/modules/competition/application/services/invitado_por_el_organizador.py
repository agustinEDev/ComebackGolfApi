"""Si el organizador ya invitó a alguien a su torneo (ADR-066)."""

from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


async def invitado_por_el_organizador(
    uow: CompetitionUnitOfWorkInterface,
    competition_id: CompetitionId,
    user_id: UserId,
    correo: str | None,
    pendiente: Enrollment | None,
) -> bool:
    """
    Con el uow abierto: una inscripción INVITED (`pendiente`, la suya sin decidir) o una
    invitación viva a su cuenta o a su correo verificado (`correo`). Eso ya es su
    aprobación: el enlace que pide aprobar cada entrada le deja entrar directo.
    """
    if pendiente is not None and pendiente.status is EnrollmentStatus.INVITED:
        return True
    invitacion = await uow.invitations.pendiente_de(
        user_id, correo, competition_id, ahora_utc_sin_zona()
    )
    return invitacion is not None
