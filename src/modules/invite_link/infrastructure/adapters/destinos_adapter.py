"""
Adaptador: los torneos y las partidas rápidas, vistos desde los enlaces (ADR-066, ADR-067).

Cada módulo aplica sus reglas con sus casos de uso; aquí solo se traducen sus respuestas
y sus errores a los del puerto, y se pone el nombre del campo.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from src.modules.competition.application.dto.invitation_dto import (
    ClaimPersonalInvitationRequestDTO,
)
from src.modules.competition.application.dto.invite_link_entry_dto import (
    ApproveLinkRequestsRequestDTO,
    GetCompetitionInviteCardRequestDTO,
    JoinCompetitionByLinkRequestDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    EntradaPorEnlaceNoDisponibleError as TorneoNoDisponibleError,
    InvitacionPersonalNoDisponibleError,
    MotivoDeLaInvitacionPersonal,
)
from src.modules.competition.application.services.genero_obligatorio import GenderRequiredError
from src.modules.competition.application.services.handicap_obligatorio import (
    HandicapRequiredError,
)
from src.modules.competition.application.use_cases.approve_link_requests_use_case import (
    ApproveLinkRequestsUseCase,
)
from src.modules.competition.application.use_cases.claim_personal_invitation_use_case import (
    ClaimPersonalInvitationUseCase,
)
from src.modules.competition.application.use_cases.get_competition_invite_card_use_case import (
    GetCompetitionInviteCardUseCase,
)
from src.modules.competition.application.use_cases.join_competition_by_invite_link_use_case import (
    JoinCompetitionByInviteLinkUseCase,
)
from src.modules.golf_course.domain.repositories.golf_course_unit_of_work_interface import (
    GolfCourseUnitOfWorkInterface,
)
from src.modules.golf_course.domain.value_objects.golf_course_id import GolfCourseId
from src.modules.invite_link.application.ports.destinos_port import (
    BarraFijaError,
    BarraNoValidaError,
    DestinoDesaparecidoError,
    DestinoNoDisponibleError,
    EntradaEnElDestino,
    FichaDelDestino,
    HuecoNoDisponibleError,
    HuecoReservado,
    IDestinosDeLosEnlaces,
    PerfilIncompletoParaEntrarError,
)
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.quick_match.application.dto.quick_match_dto import (
    CheckSlotTeeRequestDTO,
    ClaimReservedSlotRequestDTO,
    GetQuickMatchInviteCardRequestDTO,
    PublishClaimedSlotRequestDTO,
)
from src.modules.quick_match.application.exceptions import (
    EntradaPorEnlaceNoDisponibleError as PartidaNoDisponibleError,
    HuecoReservadoNoDisponibleError,
    InvalidTeeSelectionError,
    PerfilIncompletoParaOcuparError,
    QuickMatchNotFoundError,
    TeeLockedError,
)
from src.modules.quick_match.application.use_cases.check_slot_tee_use_case import (
    CheckSlotTeeUseCase,
)
from src.modules.quick_match.application.use_cases.claim_reserved_slot_use_case import (
    ClaimReservedSlotUseCase,
)
from src.modules.quick_match.application.use_cases.get_quick_match_invite_card_use_case import (
    GetQuickMatchInviteCardUseCase,
)
from src.modules.quick_match.application.use_cases.publish_claimed_slot_use_case import (
    PublishClaimedSlotUseCase,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.value_objects.estado_de_la_entrada import EstadoDeLaEntrada
from src.shared.domain.value_objects.motivo_del_hueco import MotivoDelHueco


@contextmanager
def _errores_de_la_barra() -> Iterator[None]:
    """Los errores de la barra de la partida, a los del puerto: en un solo sitio (ADR-067)."""
    try:
        yield
    except InvalidTeeSelectionError as e:
        raise BarraNoValidaError() from e
    except TeeLockedError as e:
        raise BarraFijaError() from e


class DestinosDeLosEnlacesAdapter(IDestinosDeLosEnlaces):
    """Los casos de uso de cada módulo, y los campos para su nombre."""

    def __init__(
        self,
        ficha_del_torneo: GetCompetitionInviteCardUseCase,
        entrar_en_el_torneo: JoinCompetitionByInviteLinkUseCase,
        ficha_de_la_partida: GetQuickMatchInviteCardUseCase,
        golf_course_uow: GolfCourseUnitOfWorkInterface,
        ocupar_hueco: ClaimReservedSlotUseCase,
        publicar_lo_ocupado: PublishClaimedSlotUseCase,
        aprobar_las_del_enlace: ApproveLinkRequestsUseCase,
        comprobar_barra: CheckSlotTeeUseCase,
        ocupar_invitacion: ClaimPersonalInvitationUseCase,
    ):
        self._ficha_del_torneo = ficha_del_torneo
        self._entrar_en_el_torneo = entrar_en_el_torneo
        self._ficha_de_la_partida = ficha_de_la_partida
        self._golf_course_uow = golf_course_uow
        # Ocupar un hueco reservado de una partida (ADR-066)
        self._ocupar_hueco = ocupar_hueco
        self._publicar_lo_ocupado = publicar_lo_ocupado
        # Al apagar «aprobar cada entrada», las solicitudes del enlace entran solas
        self._aprobar_las_del_enlace = aprobar_las_del_enlace
        # La barra elegida, antes de bloquear el enlace (ADR-067)
        self._comprobar_barra = comprobar_barra
        # Entrar en un torneo con su invitación personal (ADR-067)
        self._ocupar_invitacion = ocupar_invitacion

    async def _campo(self, golf_course_id: UUID | None) -> str | None:
        if golf_course_id is None:
            return None
        # Sin `async with`: solo lee, y su commit soltaría los bloqueos de quien relee la
        # ficha con el destino bloqueado (pedir y sacar otro un enlace personal, ADR-067)
        campo = await self._golf_course_uow.golf_courses.find_by_id(GolfCourseId(golf_course_id))
        return campo.name if campo is not None else None

    async def ficha(
        self, kind: InviteTargetKind, target_id: UUID, viewer: UserId | None = None
    ) -> FichaDelDestino | None:
        if kind is InviteTargetKind.COMPETITION:
            try:
                torneo = await self._ficha_del_torneo.execute(
                    GetCompetitionInviteCardRequestDTO(
                        competition_id=target_id,
                        viewer_id=viewer.value if viewer is not None else None,
                    )
                )
            except CompetitionNotFoundError:
                return None
            return FichaDelDestino(
                creator_id=UserId(torneo.creator_id),
                name=torneo.name,
                date=torneo.start_date,
                course_name=await self._campo(torneo.golf_course_id),
                format=torneo.tournament_type,
                free_places=torneo.free_places,
                state=torneo.state,
                approval_allowed=torneo.is_private,
                viewer_invited=torneo.viewer_invited,
                personal_state=torneo.personal_state,
                full_slots=frozenset(torneo.no_room_personal_invitations),
                # Quien mira y ya juega en él: quien usó su enlace personal y sigue (ADR-067)
                players=frozenset({viewer})
                if viewer is not None and torneo.viewer_enrolled
                else frozenset(),
                # Cada invitación personal pendiente, el sitio de su enlace (ADR-067)
                reserved_slots=tuple(
                    HuecoReservado(
                        participant_id=p.invitation_id,
                        taken_by=UserId(p.bound_user_id) if p.bound_user_id else None,
                    )
                    for p in torneo.personal_invitations
                ),
            )
        try:
            partida = await self._ficha_de_la_partida.execute(
                GetQuickMatchInviteCardRequestDTO(quick_match_id=target_id)
            )
        except QuickMatchNotFoundError:
            return None
        return FichaDelDestino(
            creator_id=UserId(partida.creator_id),
            name=partida.name,
            date=None,
            played_at=partida.played_at,
            course_name=await self._campo(partida.golf_course_id),
            format=partida.format or None,
            # Una partida no tiene plazas por enlace: solo huecos, cada uno con el suyo
            free_places=None,
            state=EstadoDeLaEntrada.CLOSED,
            players=frozenset(UserId(i) for i in partida.player_ids),
            reserved_slots=tuple(
                HuecoReservado(
                    participant_id=h.participant_id,
                    tee_color=h.tee_color,
                    tee_gender=h.tee_gender,
                    tee_editable=h.tee_editable,
                )
                for h in partida.reserved_slots
            ),
        )

    async def entrar(
        self,
        kind: InviteTargetKind,
        target_id: UUID,
        user_id: UserId,
        link_id: UUID,
        requires_approval: bool = False,
    ) -> EntradaEnElDestino:
        # Solo un torneo: una partida rápida no tiene enlace de grupo (ADR-067), y entrar no
        # llega con uno suyo (no está vivo)
        try:
            torneo = await self._entrar_en_el_torneo.execute(
                JoinCompetitionByLinkRequestDTO(
                    competition_id=target_id,
                    user_id=user_id.value,
                    invite_link_id=link_id,
                    requires_approval=requires_approval,
                )
            )
        except TorneoNoDisponibleError as e:
            raise DestinoNoDisponibleError(e.motivo) from e
        except GenderRequiredError as e:
            raise PerfilIncompletoParaEntrarError("GENDER_REQUIRED") from e
        except HandicapRequiredError as e:
            raise PerfilIncompletoParaEntrarError("HANDICAP_REQUIRED") from e
        except CompetitionNotFoundError as e:
            raise DestinoDesaparecidoError() from e
        return EntradaEnElDestino(
            already_in=torneo.already_in,
            pending_approval=torneo.pending_approval,
            repeated_request=torneo.repeated_request,
        )

    async def reclamar(
        self,
        kind: InviteTargetKind,
        target_id: UUID,
        user_id: UserId,
        link_id: UUID,
        participant_id: UUID,
        tee_color: str | None = None,
        tee_gender: str | None = None,
    ) -> EntradaEnElDestino:
        if kind is InviteTargetKind.COMPETITION:
            return await self._entra_con_la_invitacion(target_id, user_id, link_id, participant_id)
        try:
            with _errores_de_la_barra():
                hueco = await self._ocupar_hueco.execute(
                    ClaimReservedSlotRequestDTO(
                        quick_match_id=target_id,
                        user_id=user_id.value,
                        invite_link_id=link_id,
                        participant_id=participant_id,
                        tee_color=tee_color,
                        tee_gender=tee_gender,
                    )
                )
        except PartidaNoDisponibleError as e:
            raise DestinoNoDisponibleError(e.motivo) from e
        except HuecoReservadoNoDisponibleError as e:
            raise HuecoNoDisponibleError(e.motivo) from e
        except PerfilIncompletoParaOcuparError as e:
            raise PerfilIncompletoParaEntrarError(e.error_code) from e
        except QuickMatchNotFoundError as e:
            raise DestinoDesaparecidoError() from e
        return EntradaEnElDestino(
            already_in=hueco.already_in, slot_name=hueco.slot_name, finished=hueco.finished
        )

    async def _entra_con_la_invitacion(
        self, target_id: UUID, user_id: UserId, link_id: UUID, invitacion_id: UUID
    ) -> EntradaEnElDestino:
        """
        El sitio de un torneo es su invitación personal (ADR-067): se ata a quien entra y
        se acepta. Atada a otro, como un hueco ocupado; el perfil incompleto, tal cual.
        """
        try:
            entrada = await self._ocupar_invitacion.execute(
                ClaimPersonalInvitationRequestDTO(
                    competition_id=target_id,
                    invitation_id=invitacion_id,
                    user_id=user_id.value,
                    invite_link_id=link_id,
                )
            )
        except InvitacionPersonalNoDisponibleError as e:
            if e.motivo is MotivoDeLaInvitacionPersonal.TAKEN:
                raise HuecoNoDisponibleError(MotivoDelHueco.SLOT_TAKEN) from e
            if e.motivo is MotivoDeLaInvitacionPersonal.ALREADY_PLAYING:
                raise HuecoNoDisponibleError(MotivoDelHueco.ALREADY_PLAYING) from e
            raise DestinoNoDisponibleError(EstadoDeLaEntrada(e.motivo)) from e
        except GenderRequiredError as e:
            raise PerfilIncompletoParaEntrarError("GENDER_REQUIRED") from e
        except HandicapRequiredError as e:
            raise PerfilIncompletoParaEntrarError("HANDICAP_REQUIRED") from e
        return EntradaEnElDestino(already_in=entrada.already_in, slot_name=entrada.invitee_name)

    async def comprueba_la_barra(
        self,
        kind: InviteTargetKind,
        target_id: UUID,
        participant_id: UUID,
        tee_color: str,
        tee_gender: str | None,
    ) -> None:
        if kind is not InviteTargetKind.QUICK_MATCH:
            # Un torneo no tiene huecos: ocupar dirá CLOSED
            return
        with _errores_de_la_barra():
            await self._comprobar_barra.execute(
                CheckSlotTeeRequestDTO(
                    quick_match_id=target_id,
                    participant_id=participant_id,
                    tee_color=tee_color,
                    tee_gender=tee_gender,
                )
            )

    async def aprueba_las_solicitudes(
        self,
        kind: InviteTargetKind,
        target_id: UUID,
        organizador: UserId,
        link_id: UUID,
    ) -> list[UserId]:
        # Solo un torneo pide aprobar cada entrada
        if kind is not InviteTargetKind.COMPETITION:
            return []
        aprobadas = await self._aprobar_las_del_enlace.execute(
            ApproveLinkRequestsRequestDTO(
                competition_id=target_id,
                organizer_id=organizador.value,
                invite_link_id=link_id,
            )
        )
        return [UserId(u) for u in aprobadas.user_ids]

    async def publica_lo_ocupado(
        self, kind: InviteTargetKind, target_id: UUID, user_id: UserId
    ) -> None:
        # Solo llega con una partida: un torneo no tiene huecos (CLOSED antes de entrar)
        await self._publicar_lo_ocupado.execute(
            PublishClaimedSlotRequestDTO(quick_match_id=target_id, user_id=user_id.value)
        )
