"""
Caso de Uso: entrar en una partida rápida con el enlace de invitación (ADR-066).

Como añadir a un amigo, pero sin amistad: el enlace es la invitación del creador. Solo
mientras está pendiente y con hueco; sin barras (las elige luego) y, en un formato por
parejas, sin equipo: se lo pone el creador, y sin él no se empieza (Agustín, 10 dic 2026).
Quien llama ya ha comprobado el enlace (vivo, no es del propio creador, sin bloqueo).
"""

from src.modules.quick_match.application.dto.quick_match_dto import (
    JoinQuickMatchByLinkRequestDTO,
    JoinQuickMatchByLinkResponseDTO,
)
from src.modules.quick_match.application.exceptions import (
    EntradaPorEnlaceNoDisponibleError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.ports.bloqueos_con_los_jugadores_interface import (
    IBloqueosConLosJugadores,
)
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import (
    EstadoDeLaEntrada,
    estado_de_la_entrada,
)


class JoinQuickMatchByInviteLinkUseCase:
    """
    - Ya participante: no cambia nada (`already_in`).
    - Le quitó el creador, o no pendiente (empezada, terminada, cancelada): `CLOSED`.
      Sin hueco: `FULL`.

    La partida se bloquea antes que la cuenta, como al añadir a un amigo (ADR-059): dos a
    la vez por el último hueco se esperan en su fila y entra uno.
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        bloqueos: IBloqueosConLosJugadores | None = None,
    ):
        self._uow = uow
        self._user_uow = user_uow
        # Los bloqueos con los que ya juegan, mirados con la partida bloqueada (B1)
        self._bloqueos = bloqueos

    async def execute(
        self, request: JoinQuickMatchByLinkRequestDTO
    ) -> JoinQuickMatchByLinkResponseDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si la partida no existe
            EntradaPorEnlaceNoDisponibleError: `CLOSED` o `FULL`
        """
        user_id = UserId(request.user_id)
        async with self._uow:
            partida = await self._uow.quick_matches.find_by_id_for_update(
                QuickMatchId(request.quick_match_id)
            )
            if partida is None:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
            participant_id = ParticipantId(user_id.value)
            if partida.is_participant(participant_id):
                return JoinQuickMatchByLinkResponseDTO(already_in=True)
            # A quien quitó el creador, el enlace no le deja volver (Agustín, 10 dic 2026)
            if partida.was_removed_by_creator(participant_id):
                raise EntradaPorEnlaceNoDisponibleError(EstadoDeLaEntrada.CLOSED)
            estado = estado_de_la_entrada(
                abierta=partida.status.is_pending(), libres=partida.free_places()
            )
            if estado is not EstadoDeLaEntrada.OPEN:
                raise EntradaPorEnlaceNoDisponibleError(estado)
            # Con los que juegan AHORA, en esta transacción: dos bloqueados entre sí que
            # entran a la vez se esperan en la fila de la partida, y el segundo ya ve al
            # primero (B1). Cerrada, sin decir por qué
            jugadores = [p.user_id for p in partida.registered_participants() if p.user_id]
            if self._bloqueos is not None and await self._bloqueos.hay_bloqueo(user_id, jugadores):
                raise EntradaPorEnlaceNoDisponibleError(EstadoDeLaEntrada.CLOSED)

            await bloquea_la_cuenta_activa(self._user_uow.users, user_id)
            participante = QuickMatchParticipant.for_user(
                user_id, joined_via_link_id=request.invite_link_id
            )
            if partida.uses_teams():
                partida.add_participant_without_team(participante)
            else:
                partida.add_participant(participante)
            await self._uow.quick_matches.update(partida)
        return JoinQuickMatchByLinkResponseDTO(already_in=False)
