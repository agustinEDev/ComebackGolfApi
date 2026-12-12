"""Al quitar o rechazar a alguien, se retiran sus invitaciones abiertas a ese torneo (ADR-066)."""

from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)


async def retirar_sus_invitaciones(
    uow: CompetitionUnitOfWorkInterface,
    usuarios: UserRepositoryInterface | None,
    inscripcion: Enrollment,
) -> None:
    """
    Con el uow abierto: retira (CANCELLED) las invitaciones PENDING u ON_HOLD de quien el
    organizador acaba de quitar o rechazar, a su cuenta y a su correo. Si no, una invitación
    de antes le readmitiría o le seguiría abriendo el torneo (11 dic 2026). Sin aviso,
    como cuando las retira quien invita.
    """
    usuario = await usuarios.find_by_id(inscripcion.user_id) if usuarios else None
    correo = str(usuario.email.value) if usuario is not None and usuario.email is not None else None
    for invitacion in await uow.invitations.abiertas_de_para_actualizar(
        inscripcion.user_id, correo, inscripcion.competition_id
    ):
        invitacion.cancel()
        await uow.invitations.update(invitacion)
