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
from src.modules.competition.application.ports.enlaces_de_las_invitaciones_interface import (
    SIN_ENLACES,
    IEnlacesDeLasInvitaciones,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.retirar_la_invitacion import (
    avisar_de_las_retiradas,
    encolar_sus_numeros,
    retirar_la_invitacion,
)
from src.modules.competition.domain.entities.invitation import Invitation
from src.modules.competition.domain.exceptions.competition_violations import (
    InvalidInvitationStatusViolation,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.invitation_id import InvitationId
from src.modules.competition.domain.value_objects.invitation_status import InvitationStatus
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
        enlaces: IEnlacesDeLasInvitaciones = SIN_ENLACES,
    ) -> None:
        self._uow = uow
        # El enlace personal de una invitación por WhatsApp: se anula con ella (ADR-067)
        self._enlaces = enlaces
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
        async with self._uow:
            id_ = InvitationId(invitation_id)
            invitation = await self._uow.invitations.find_by_id(id_)
            quien = UserId(user_id)
            # Quien no puede retirarla no sabe que existe (el mismo 404) y no bloquea la
            # competición de otro: se mira antes de bloquear (gemelo de B-16, /code-review)
            if not invitation or not await self._puede_retirarla(invitation, quien, is_admin):
                raise InvitationNotFoundError(f"Invitation not found: {invitation_id}")

            # Una personal: antes que nada, el destino y su enlace vivo (como pedirlo y
            # entrar con él); pedirlo a la vez espera, o ve la invitación ya retirada
            personal = invitation.is_personal
            if personal:
                await self._enlaces.bloquea_el_de_la_invitacion(
                    invitation.competition_id.value, invitation.id.value
                )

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

            # La regla común (ADR-066): caducada, se queda EXPIRED; si no, retirada, y
            # su número encolado si le contaba
            hecho = await retirar_la_invitacion(self._uow, invitation)
            await encolar_sus_numeros(self._buzon, self._usuarios, [hecho])
            # Su enlace, solo si se retiró ahora o ya había caducado: el de una ya respondida
            # (aceptada) sigue siendo el de quien entró con él
            if personal and (hecho.retirada or invitation.status is InvitationStatus.EXPIRED):
                await self._enlaces.anula_el_de_la_invitacion(
                    invitation.competition_id.value, invitation.id.value
                )

        # Fuera del `async with`: lo guardado, y luego su aviso de Actividad y el error
        await avisar_de_las_retiradas(self._actividad, [hecho])
        if not hecho.retirada:
            raise InvalidInvitationStatusViolation(
                f"Invitation is in status {invitation.status.value}. Only PENDING or ON_HOLD invitations can be cancelled."
            )
