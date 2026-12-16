"""
Retirar una invitación (BE #359), lo mismo la retire quien invita que al quitar o rechazar
a su invitado (ADR-066): una sola regla para el estado, el número del icono y Actividad.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.numero_de_los_invitados import (
    numeros_de_los_invitados,
)
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.user.application.ports.buzon_de_avisos_port import IBuzonDeAvisos
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


@dataclass(frozen=True)
class InvitacionRetirada:
    """Cómo quedó: retirada (CANCELLED), caducada ahora (EXPIRED) o ya cerrada de antes."""

    invitacion: Invitation
    retirada: bool
    caducada_ahora: bool
    # Si le contaba en el número y ya no (solo una pendiente contaba)
    contaba: bool
    # Una personal que no se retira sino que se suelta de esa cuenta (ADR-067): su número
    soltada_de: UserId | None = None


async def retirar_la_invitacion(
    uow: CompetitionUnitOfWorkInterface, invitacion: Invitation
) -> InvitacionRetirada:
    """
    Con el `uow` abierto y la invitación releída con su fila bloqueada. La que caducó sin
    que nadie la pasara a EXPIRED no se retira: se quedó sin respuesta, y así consta. Una en
    espera se retira como una pendiente (15 nov 2026). Una ya respondida no cambia.
    """
    estaba_viva = invitacion.is_open()
    contaba = invitacion.is_pending()
    invitacion.check_expiration()
    if not invitacion.is_open():
        await uow.invitations.update(invitacion)
        return InvitacionRetirada(invitacion, False, estaba_viva, False)
    invitacion.cancel()
    await uow.invitations.update(invitacion)
    return InvitacionRetirada(invitacion, True, False, contaba)


async def encolar_sus_numeros(
    buzon: IBuzonDeAvisos,
    usuarios: UserRepositoryInterface,
    retiradas: Sequence[InvitacionRetirada],
) -> None:
    """En la misma transacción: el número de cada invitado al que le dejó de contar, una vez."""
    contaban = [r.invitacion for r in retiradas if r.contaba]
    soltadas = [r.soltada_de for r in retiradas if r.soltada_de is not None]
    if contaban or soltadas:
        await buzon.encola(await numeros_de_los_invitados(contaban, usuarios, soltadas))


async def avisar_de_las_retiradas(
    actividad: AvisosDeActividad, retiradas: Sequence[InvitacionRetirada]
) -> None:
    """Ya guardadas: fuera el aviso de invitado de las caducadas ahora y de las retiradas."""
    caducadas = [r.invitacion for r in retiradas if r.caducada_ahora]
    if caducadas:
        await actividad.invitations_closed(caducadas)
    for r in retiradas:
        if r.retirada:
            await actividad.invitation_withdrawn(r.invitacion)
