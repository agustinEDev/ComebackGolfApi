"""
Aceptar una invitación de antes de que el organizador le quitara o rechazara (ADR-066): se
retira y se dice con su código. La fase 0 de responder una invitación.
"""

from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.quien_ve_la_privada import posterior
from src.modules.competition.application.services.retirar_la_invitacion import (
    avisar_de_las_retiradas,
    encolar_sus_numeros,
    retirar_la_invitacion,
)
from src.modules.competition.domain.exceptions.competition_violations import (
    InvitationSupersededViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


async def retirar_si_superada(
    uow: CompetitionUnitOfWorkInterface,
    usuarios: UserRepositoryInterface,
    buzon: IBuzonDeAvisos,
    actividad: AvisosDeActividad,
    invitation_id: InvitationId,
    action: str,
    user_id: UserId,
    email: str | None,
) -> None:
    """
    Al aceptar (`action` ACCEPT; rechazarla sí se puede), una invitación suya (por su cuenta o su correo verificado, `email`) de antes
    de que el organizador le quitara o rechazara (`removed_at`) se retira como la retira
    quien invita (si ya venció, queda EXPIRED), en su propia transacción. Con la competición
    y la invitación bloqueadas, en el orden de siempre. La de otro sigue su camino (el 404
    de la fase 1), y una que no lo es, también.

    Raises:
        InvitationSupersededViolation: Si lo era y estaba viva (ya guardada la retirada)
    """
    if action != "ACCEPT":
        return
    async with uow:
        leida = await uow.invitations.find_by_id(invitation_id)
        if leida is None or not (
            leida.is_for_user(user_id) or (email is not None and leida.is_for_email(email))
        ):
            return
        await uow.competitions.find_by_id_for_update(leida.competition_id)
        invitation = await uow.invitations.find_by_id_for_update(invitation_id)
        if invitation is None or not invitation.is_open():
            return
        suya = await uow.enrollments.find_by_user_and_competition(
            user_id, invitation.competition_id
        )
        if suya is None or posterior(invitation.created_at, suya.removed_at):
            return
        if invitation.is_personal:
            # Una personal no es suya: es de un nombre, y la acaba de atar su enlace (ADR-067).
            # No se retira: sin aceptarla, quien la ató la suelta y queda libre para el invitado
            raise InvitationSupersededViolation()
        superada = await retirar_la_invitacion(uow, invitation)
        await encolar_sus_numeros(buzon, usuarios, [superada])
    await avisar_de_las_retiradas(actividad, [superada])
    # Si ya había vencido queda EXPIRED, y la fase 1 lo dice como caducada
    if superada.retirada:
        raise InvitationSupersededViolation()
