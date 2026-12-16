"""
Caso de Uso: ocupar con la cuenta un hueco reservado de una partida rápida, con el enlace
de invitación (ADR-066).

El creador guardó el sitio de «Juan» (un invitado marcado); Juan lo ocupa y desde ahí es
él: conserva lo anotado (sus golpes pasan a su cuenta), juega con el índice del hueco si
ya empezó y anota él. Se puede sin empezar, en juego y hasta 48 h después de terminar
(`SLOT_CLAIM_WINDOW`, un plazo propio; ADR-066). Quien llama ya ha comprobado el enlace.

Juega con la barra del hueco, o con otra del campo que elija al entrar, solo con la partida
sin empezar (ADR-067): su hándicap de juego y sus golpes recibidos salen de ella al leerse
(no se guarda nada calculado).
"""

from collections.abc import Callable
from datetime import datetime
from typing import cast

from src.modules.quick_match.application.dto.quick_match_dto import (
    ClaimReservedSlotRequestDTO,
    ClaimReservedSlotResponseDTO,
)
from src.modules.quick_match.application.exceptions import (
    EntradaPorEnlaceNoDisponibleError,
    HuecoReservadoNoDisponibleError,
    PerfilIncompletoParaOcuparError,
    QuickMatchNotFoundError,
)
from src.modules.quick_match.application.ports.bloqueos_con_los_jugadores_interface import (
    IBloqueosConLosJugadores,
)
from src.modules.quick_match.domain.entities.quick_match import QuickMatch
from src.modules.quick_match.domain.repositories.quick_match_unit_of_work_interface import (
    QuickMatchUnitOfWorkInterface,
)
from src.modules.quick_match.domain.services.scoring_coverage_service import (
    ScoringCoverageService,
)
from src.modules.quick_match.domain.value_objects.participant_id import ParticipantId
from src.modules.quick_match.domain.value_objects.quick_match_id import QuickMatchId
from src.modules.quick_match.domain.value_objects.quick_match_participant import (
    QuickMatchParticipant,
)
from src.modules.quick_match.domain.value_objects.quick_match_status import QuickMatchStatus
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.aviso_push import AvisoPush
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco


class ClaimReservedSlotUseCase:
    """
    Con la partida bloqueada (dos a la vez por el mismo hueco: ocupa uno):

    - Ya ocupó ese hueco: no cambia nada (`already_in`). Ya juega en ella: ALREADY_PLAYING.
    - Le quitó el creador, fuera de plazo (cancelada, o terminada hace más de 48 h) o un
      bloqueo con cualquier jugador con cuenta: CLOSED, sin decir por qué.
    - Ocupado por otro, no es un hueco, o un sitio de WhatsApp sin confirmar: SLOT_TAKEN.

    En juego, el número del icono de quien entra (una partida más en juego). Terminada,
    `finished`: lo suyo lo publica quien llama después de guardar (PublishClaimedSlotUseCase).
    """

    def __init__(
        self,
        uow: QuickMatchUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        bloqueos: IBloqueosConLosJugadores,
        *,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
        cobertura: ScoringCoverageService | None = None,
    ):
        self._uow = uow
        # El reparto de anotadores, para saber quién anotaba el hueco al ocuparlo (ADR-066)
        self._cobertura = cobertura or ScoringCoverageService()
        self._user_uow = user_uow
        self._bloqueos = bloqueos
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
        # Un solo `async with`: quien llama puede tener bloqueado (y gastado) el enlace en
        # la misma sesión, y se confirma todo junto al salir (ADR-067)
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
                        slot_name=actual.claimed_slot.name,
                    )
                raise HuecoReservadoNoDisponibleError(MotivoDelHueco.ALREADY_PLAYING)
            # Una sola hora para todo (con la fila ya bloqueada): las dos comprobaciones
            # del plazo no pueden discrepar en el límite
            ahora = self._reloj()
            await self._puede_entrar(partida, user_id, ahora)
            hueco = partida.find_participant(hueco_id)
            # Un sitio de WhatsApp aún sin nombre ni barra no se ocupa todavía (ADR-067)
            if hueco is None or not hueco.is_open_slot or hueco.prepared:
                raise HuecoReservadoNoDisponibleError(MotivoDelHueco.SLOT_TAKEN)

            await bloquea_la_cuenta_activa(self._user_uow.users, user_id)
            if partida.status.is_pending():
                await self._exige_el_perfil(partida, hueco, user_id)
            # El último hoyo anotado al ocupar: lo de la cola del anotador, como mucho uno más
            ultimo = await self._uow.quick_match_hole_scores.last_scored_hole(partida.id)
            partida.claim_slot(
                hueco_id,
                user_id,
                request.invite_link_id,
                ahora,
                last_hole=ultimo,
                covered_by=self._quien_lo_anota(partida, hueco_id),
            )
            # Lo anotado del invitado pasa a ser suyo
            await self._uow.quick_match_hole_scores.reassign_participant(partida.id, hueco_id, yo)
            await self._uow.quick_matches.update(partida)
            if partida.status.is_in_progress():
                await self._buzon.encola([AvisoPush.numero(user_id)])
            terminada = partida.status == QuickMatchStatus.COMPLETED

        # Lo suyo de una terminada lo publica quien llama, después de guardar
        # (PublishClaimedSlotUseCase): aquí no se toca Actividad
        return ClaimReservedSlotResponseDTO(
            already_in=False, slot_name=hueco.guest_name, finished=terminada
        )

    def _quien_lo_anota(self, partida: QuickMatch, hueco_id: ParticipantId) -> ParticipantId | None:
        """
        En juego, quién anota el hueco ahora (el reparto de este momento): lo suyo de la cola
        sigue entrando a nombre de quien lo ocupe (ADR-066). Sin empezar, nadie anota aún.
        """
        if not partida.status.is_in_progress():
            return None
        reparto = self._cobertura.compute_assignments(
            participants=partida.participants,
            scorer_ids=partida.active_scorer_ids(),
            creator_participant_id=partida.creator_participant_id,
            match_format=partida.match_format,
            self_scorers=partida.claimed_slot_ids(),
        )
        return next((s for s, cubiertos in reparto.items() if hueco_id in cubiertos), None)

    async def _exige_el_perfil(
        self,
        partida: QuickMatch,
        hueco: QuickMatchParticipant,
        user_id: UserId,
    ) -> None:
        """
        Sin empezar, lo que hace falta para jugar, como al entrar en un torneo: hándicap en
        un Stableford o un Medal con hándicap (vale el del hueco), y género si la barra del
        hueco (con la que juega) no lo dice. Empezada, lo fijado manda (R6).
        """
        # Existe: se acaba de bloquear activa
        cuenta = cast(User, await self._user_uow.users.find_by_id(user_id))
        juega_por_puntos = partida.scoring_format is not None and partida.uses_handicap()
        if juega_por_puntos and hueco.handicap is None and cuenta.handicap is None:
            raise PerfilIncompletoParaOcuparError("HANDICAP_REQUIRED")
        if hueco.tee_gender is None and cuenta.gender is None:
            raise PerfilIncompletoParaOcuparError("GENDER_REQUIRED")

    async def _puede_entrar(self, partida: QuickMatch, user_id: UserId, ahora: datetime) -> None:
        """Las puertas que cierran sin decir por qué (CLOSED), mirado con la fila bloqueada."""
        jugadores = [p.user_id for p in partida.registered_participants() if p.user_id]
        if (
            partida.was_removed_by_creator(ParticipantId(user_id.value))
            or not partida.slots_claimable_at(ahora)
            or await self._bloqueos.hay_bloqueo(user_id, jugadores)
        ):
            raise EntradaPorEnlaceNoDisponibleError(EstadoDeLaEntrada.CLOSED)
