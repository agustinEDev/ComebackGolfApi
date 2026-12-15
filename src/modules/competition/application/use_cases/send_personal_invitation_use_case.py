"""
Caso de Uso: invitar a alguien a un torneo por WhatsApp (ADR-067).

Una invitación personal, solo con el nombre: sin correo ni cuenta. Viaja como enlace
personal (`/i/<token>`) y se ata a quien entra con él, que la acepta con las reglas de
siempre. Las del organizador, el estado, el plazo, las plazas y los frenos por hora, como
cualquier invitación; no manda correo ni gasta del cupo de correos.
"""

import logging

from src.modules.competition.application.dto.invitation_dto import (
    InvitationResponseDTO,
    SendPersonalInvitationRequestDTO,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.ports.cupo_de_correos_de_invitacion_port import (
    ICupoDeCorreosDeInvitacion,
)
from src.modules.competition.application.ports.invitation_email_service_interface import (
    IInvitationEmailService,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.envio_de_invitaciones import (
    Destinatario,
    EnvioDeInvitaciones,
    Peticion,
)
from src.modules.competition.application.services.plazo_de_inscripcion import (
    PlazoDeInscripcion,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class SendPersonalInvitationUseCase:
    """Crea la invitación personal; el enlace se pide aparte (`POST /invite-links`)."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        email_service: IInvitationEmailService | None = None,
        actividad: CompetitionActivityPublisherInterface | None = None,
        plazo: PlazoDeInscripcion | None = None,
        cupo: ICupoDeCorreosDeInvitacion | None = None,
    ):
        self._user_uow = user_uow
        self._envio = EnvioDeInvitaciones(
            uow, user_uow, email_service, AvisosDeActividad(actividad), plazo, logger, cupo
        )

    async def execute(
        self, request: SendPersonalInvitationRequestDTO, is_admin: bool = False
    ) -> InvitationResponseDTO:
        """
        Raises:
            Las del organizador, el estado, el plazo, las plazas y los frenos por hora
        """
        inviter_id = UserId(request.inviter_id)

        async def destinatario_de(_competition: Competition) -> Destinatario:
            # La cuenta de quien invita, activa y bloqueada hasta guardar (ADR-059)
            await bloquea_la_cuenta_activa(self._user_uow.users, inviter_id)
            return Destinatario(
                correo=None,
                correo_de_la_pendiente=None,
                user_id=None,
                nombre=None,
                por_correo=False,
                nombre_personal=request.invitee_name,
            )

        return await self._envio.enviar(
            Peticion(
                competition_ref=request.competition_id,
                inviter_id=inviter_id,
                personal_message=request.personal_message,
                is_admin=is_admin,
            ),
            destinatario_de,
        )
