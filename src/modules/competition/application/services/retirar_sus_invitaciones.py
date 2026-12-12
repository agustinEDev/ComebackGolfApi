"""Al quitar o rechazar a alguien, se retiran sus invitaciones abiertas a ese torneo (ADR-066)."""

from src.modules.competition.application.services.correo_del_invitado import (
    correo_del_invitado,
)
from src.modules.competition.application.services.retirar_la_invitacion import (
    InvitacionRetirada,
    retirar_la_invitacion,
)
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
) -> list[InvitacionRetirada]:
    """
    Con el uow abierto: retira las invitaciones PENDING u ON_HOLD de quien el organizador
    acaba de quitar o rechazar, a su cuenta y, si lo ha verificado, a su correo (F-07: sin
    verificar, esa dirección no es suya). Si no, una invitación de antes le readmitiría o le
    seguiría abriendo el torneo (11 dic 2026). Cada una como la retira quien invita
    (`retirar_la_invitacion`): quien llama encola los números y, ya guardado, avisa.
    """
    usuario = await usuarios.find_by_id(inscripcion.user_id) if usuarios else None
    correo = (
        correo_del_invitado(str(usuario.email.value), usuario.email_verified)
        if usuario is not None and usuario.email is not None
        else None
    )
    return [
        await retirar_la_invitacion(uow, invitacion)
        for invitacion in await uow.invitations.abiertas_de_para_actualizar(
            inscripcion.user_id, correo, inscripcion.competition_id
        )
    ]
