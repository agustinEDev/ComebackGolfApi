"""Si el enlace de un torneo está cerrado para quien entra (ADR-066)."""

from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.user.domain.value_objects.user_id import UserId


async def cerrada_para_el(
    uow: CompetitionUnitOfWorkInterface,
    competition_id: CompetitionId,
    user_id: UserId,
    correo: str | None,
    existente: Enrollment | None,
    invitado: bool,
) -> bool:
    """
    Con el uow abierto: a quien quitó o rechazó el organizador, el enlace no le deja volver
    salvo que le vuelva a invitar (`invitado`); ni a quien le retiró su última invitación (a
    su cuenta o a su correo verificado, `correo`), hasta que le vuelva a invitar (B2). Lo
    usan entrar y la vista previa, que así lo dice antes de pulsar (2.ª pasada del Kind).
    """
    # Ya dentro: entrar le dice `already_in`, no que está cerrado
    if existente is not None and existente.status is EnrollmentStatus.APPROVED:
        return False
    if existente is not None and existente.removed_by_organizer and not invitado:
        return True
    return await uow.invitations.la_ultima_esta_retirada(user_id, correo, competition_id)
