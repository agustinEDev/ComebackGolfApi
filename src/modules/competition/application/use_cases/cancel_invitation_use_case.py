"""
Caso de uso: retirar una invitacion pendiente (BE #359).

Antes no habia forma: quien invitaba a la persona equivocada solo podia esperar
los 7 dias a que caducara. La retiran el organizador, quien la envio o un admin;
queda CANCELLED y el invitado no recibe aviso.
"""

from uuid import UUID

from src.modules.competition.application.exceptions import (
    InvitationNotFoundError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.numero_de_los_invitados import (
    numeros_de_los_invitados,
)
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.exceptions.competition_violations import (
    InvalidInvitationStatusViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class CancelInvitationUseCase:
    """Retira una invitacion pendiente."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        actividad: CompetitionActivityPublisherInterface | None = None,
        *,
        usuarios: UserRepositoryInterface,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ) -> None:
        self._uow = uow
        # El número del icono del invitado, por su cuenta y por su correo verificado
        # (F-07), en la misma transacción que la invitación (ADR-063)
        self._usuarios = usuarios
        self._buzon = buzon
        # Los avisos de Actividad (BE-2); sin el, no se avisa
        self._actividad = AvisosDeActividad(actividad)

    async def _puede_retirarla(self, invitation: Invitation, quien: UserId, is_admin: bool) -> bool:
        """El admin, quien la mandó o quien organiza la competición."""
        if is_admin or invitation.inviter_id == quien:
            return True
        competition = await self._uow.competitions.find_by_id(invitation.competition_id)
        return competition is not None and competition.is_creator(quien)

    async def execute(self, invitation_id: UUID, user_id: UUID, is_admin: bool = False) -> None:
        """
        Raises:
            InvitationNotFoundError: Si no existe o quien la retira no es el organizador,
                quien la envio ni un admin
            InvalidInvitationStatusViolation: Si ya no esta pendiente ni en espera
        """
        caducada_ahora = False
        async with self._uow:
            id_ = InvitationId(invitation_id)
            invitation = await self._uow.invitations.find_by_id(id_)
            quien = UserId(user_id)
            # Quien no puede retirarla no sabe que existe (el mismo 404) y no bloquea la
            # competición de otro: se mira antes de bloquear (gemelo de B-16, /code-review)
            if not invitation or not await self._puede_retirarla(invitation, quien, is_admin):
                raise InvitationNotFoundError(f"Invitation not found: {invitation_id}")

            # Bloqueadas, y en este orden: la competicion y despues la invitacion,
            # como aceptarla. Sin bloqueo, retirar y aceptar a la vez leian las dos
            # PENDING y quedaba un jugador inscrito con la invitacion retirada
            # (CodeRabbit en la #488). Se decide con lo leido ya bloqueado
            competition = await self._uow.competitions.find_by_id_for_update(
                invitation.competition_id
            )
            invitation = await self._uow.invitations.find_by_id_for_update(id_)
            if not invitation:
                raise InvitationNotFoundError(f"Invitation not found: {invitation_id}")

            # Y otra vez con lo leído bloqueado
            es_el_organizador = competition is not None and competition.is_creator(quien)
            if not is_admin and invitation.inviter_id != quien and not es_el_organizador:
                raise InvitationNotFoundError(f"Invitation not found: {invitation_id}")

            # Una que caduco sin que nadie la pasara a EXPIRED no se retira: se
            # quedo sin respuesta, y asi debe constar. Una en espera de que se
            # reabra la inscripcion se retira como una pendiente (15 nov 2026)
            estaba_viva = invitation.is_open()
            # Solo una pendiente contaba en el número; una en espera, no
            contaba = invitation.is_pending()
            invitation.check_expiration()
            if not invitation.is_open():
                await self._uow.invitations.update(invitation)
                no_pendiente = invitation.status.value
                caducada_ahora = estaba_viva
            else:
                invitation.cancel()
                await self._uow.invitations.update(invitation)
                no_pendiente = None
            # Retirada, ya no le cuenta a su invitado. Una ya respondida, en espera o
            # caducada por la hora no contaba: nada cambia
            if contaba and no_pendiente is None:
                await self._buzon.encola(
                    await numeros_de_los_invitados([invitation], self._usuarios)
                )

        # Fuera del `async with`: el paso a EXPIRED se guarda, se retira su aviso
        # de invitado (22 oct 2026) y luego se dice
        if no_pendiente and caducada_ahora:
            await self._actividad.invitations_closed([invitation])
        if no_pendiente:
            raise InvalidInvitationStatusViolation(
                f"Invitation is in status {no_pendiente}. Only PENDING or ON_HOLD invitations can be cancelled."
            )

        # Retirada y guardada: su aviso desaparece de Actividad (BE-2)
        await self._actividad.invitation_withdrawn(invitation)
