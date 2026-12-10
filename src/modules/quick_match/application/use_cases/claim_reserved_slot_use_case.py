"""
Caso de Uso: ocupar con la cuenta un hueco reservado de una partida rápida, con el enlace
de invitación (ADR-066).

El creador guardó el sitio de «Juan» (un invitado marcado); Juan lo ocupa y desde ahí es
él: conserva lo anotado (sus golpes pasan a su cuenta), juega con el índice del hueco si
ya empezó y anota él. Se puede sin empezar, en juego y hasta 7x24 h después de terminar
(el plazo de la reapertura, ADR-065). Quien llama ya ha comprobado el enlace.
"""

import logging
from collections.abc import Callable
from datetime import datetime

from src.modules.quick_match.application.dto.quick_match_dto import (
    ClaimReservedSlotRequestDTO,
    ClaimReservedSlotResponseDTO,
)
from src.modules.quick_match.application.exceptions import (
    EntradaPorEnlaceNoDisponibleError,
    HuecoReservadoNoDisponibleError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.ports.bloqueos_con_los_jugadores_interface import (
    IBloqueosConLosJugadores,
)
from src.modules.quick_match.application.ports.round_achievements_publisher_interface import (
    RoundAchievementsPublisherInterface,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada

logger = logging.getLogger(__name__)

SLOT_TAKEN = "SLOT_TAKEN"
ALREADY_PLAYING = "ALREADY_PLAYING"


class ClaimReservedSlotUseCase:
    """
    Con la partida bloqueada (dos a la vez por el mismo hueco: ocupa uno):

    - Ya ocupó ese hueco: no cambia nada (`already_in`). Ya juega en ella: ALREADY_PLAYING.
    - Le quitó el creador, fuera de plazo (cancelada, o terminada hace más de 7x24 h) o un
      bloqueo con cualquier jugador con cuenta: CLOSED, sin decir por qué.
    - Ocupado por otro, o no es un hueco: SLOT_TAKEN.

    En juego, el número del icono de quien entra (una partida más en juego). Terminada, se
    publica lo suyo en su sitio y sin alerta, después de guardar: si falla, ha entrado igual.
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        bloqueos: IBloqueosConLosJugadores | None = None,
        achievements: RoundAchievementsPublisherInterface | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._user_uow = user_uow
        self._bloqueos = bloqueos
        self._achievements = achievements
        self._buzon = buzon
        self._reloj = reloj

    async def execute(self, request: ClaimReservedSlotRequestDTO) -> ClaimReservedSlotResponseDTO:
        """
        Raises:
            QuickMatchNotFoundError: Si la partida no existe
            EntradaPorEnlaceNoDisponibleError: CLOSED
            HuecoReservadoNoDisponibleError: SLOT_TAKEN o ALREADY_PLAYING
        """
        user_id = UserId(request.user_id)
        yo = ParticipantId(user_id.value)
        hueco_id = ParticipantId(request.participant_id)
        async with self._uow:
            partida = await self._uow.quick_matches.find_by_id_for_update(
                QuickMatchId(request.quick_match_id)
            )
            if partida is None:
                raise QuickMatchNotFoundError(f"Quick match not found: {request.quick_match_id}")
            actual = partida.find_participant(yo)
            if actual is not None:
                if actual.claimed_slot is not None and actual.claimed_slot.slot_id == hueco_id:
                    return ClaimReservedSlotResponseDTO(
                        already_in=True,
                        slot_name=_nombre(
                            actual.claimed_slot.first_name, actual.claimed_slot.last_name
                        ),
                    )
                raise HuecoReservadoNoDisponibleError(ALREADY_PLAYING)
            await self._puede_entrar(partida, user_id)
            hueco = partida.find_participant(hueco_id)
            if hueco is None or not hueco.is_open_slot:
                raise HuecoReservadoNoDisponibleError(SLOT_TAKEN)

            await bloquea_la_cuenta_activa(self._user_uow.users, user_id)
            partida.claim_slot(hueco_id, user_id, request.invite_link_id, self._reloj())
            # Lo anotado del invitado pasa a ser suyo
            for golpe in await self._uow.quick_match_hole_scores.find_by_match(partida.id):
                if golpe.participant_id == hueco_id:
                    golpe.reassign_to(yo)
                    await self._uow.quick_match_hole_scores.update(golpe)
            await self._uow.quick_matches.update(partida)
            if partida.status.is_in_progress():
                await self._buzon.encola([AvisoPush.numero(user_id)])
            terminada = partida.status == QuickMatchStatus.COMPLETED
            fin = partida.finished_at

        nombre = _nombre(hueco.first_name, hueco.last_name)
        if terminada:
            await self._publica(str(partida.id.value), user_id, fin)
        return ClaimReservedSlotResponseDTO(already_in=False, slot_name=nombre, quiet=terminada)

    async def _puede_entrar(self, partida: QuickMatch, user_id: UserId) -> None:
        """Las puertas que cierran sin decir por qué (CLOSED), mirado con la fila bloqueada."""
        jugadores = [p.user_id for p in partida.registered_participants() if p.user_id]
        if (
            partida.was_removed_by_creator(ParticipantId(user_id.value))
            or not partida.slots_claimable_at(self._reloj())
            or (self._bloqueos is not None and await self._bloqueos.hay_bloqueo(user_id, jugadores))
        ):
            raise EntradaPorEnlaceNoDisponibleError(EstadoDeLaEntrada.CLOSED)

    async def _publica(self, quick_match_id: str, user_id: UserId, fin: datetime | None) -> None:
        """Lo suyo de una terminada, sin que un fallo deshaga que ya está dentro."""
        if self._achievements is None:
            return
        try:
            await self._achievements.publish_claimed(quick_match_id, user_id, fin)
        except Exception:
            logger.warning(
                "Could not publish a claimed slot of quick match %s", quick_match_id, exc_info=True
            )


def _nombre(first_name: str | None, last_name: str | None) -> str:
    """El nombre del hueco, como lo tecleó el creador («Juan Pérez»)."""
    return f"{first_name} {last_name}"
