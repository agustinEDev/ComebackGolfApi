"""Caso de Uso: Al apagar «aprobar cada entrada», las solicitudes del enlace entran solas."""

import logging
from uuid import UUID

from src.modules.competition.application.dto.invite_link_entry_dto import (
    ApproveLinkRequestsRequestDTO,
    ApproveLinkRequestsResponseDTO,
)
from src.modules.competition.application.exceptions import CompetitionFullError
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.aprobar_una_solicitud import (
    Aprobada,
    aprobar_la_inscripcion,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.baja_de_la_competicion import (
    DraftInProgressError,
)
from src.modules.competition.application.services.equipos_formados import TeamsFormedError
from src.modules.competition.application.services.genero_obligatorio import (
    PerfilIncompletoError,
)
from src.modules.competition.application.services.invitaciones_al_cerrar import (
    avisar_al_llenarse,
)
from src.modules.competition.application.services.numero_de_los_invitados import (
    las_que_contaban,
    numeros_de_los_invitados,
)
from src.modules.competition.application.services.numero_del_icono import los_que_organizan
from src.modules.competition.application.services.plazo_de_inscripcion import (
    EnrollmentDeadlinePassedError,
    PlazoDeInscripcion,
)
from src.modules.competition.application.services.puerta_del_enlace import abierta_al_enlace
from src.modules.competition.domain.entities.enrollment import Enrollment, EnrollmentStateError
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)

# Ya no entra nadie más: sin sitio, pasado el plazo, cerrado o equipos que no se reinician
_NO_ENTRA_NADIE = (
    CompetitionFullError,
    EnrollmentDeadlinePassedError,
    EnrollmentStateError,
    DraftInProgressError,
    TeamsFormedError,
)


class ApproveLinkRequestsUseCase:
    """
    El organizador apagó «aprobar cada entrada» en el enlace de su torneo (ADR-066): con el
    torneo abierto al enlace, las solicitudes que llegaron por un enlace (o por ese, si se
    dice: uno anulado) entran por orden de llegada mientras quepan, con
    las reglas de aprobar una a mano (`aprobar_la_inscripcion`). A quien le falta perfil
    se queda pendiente y se sigue con la siguiente; cuando ya no cabe nadie, se para y las
    demás siguen pendientes, para decidirlas a mano.

    Con la competición bloqueada, como aprobar a mano: una cosa tras otra. A cada una,
    «aceptado», como al aprobarla; al organizador, solo su número (lo hace él mismo).
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        user_repository: UserRepositoryInterface,
        actividad: CompetitionActivityPublisherInterface | None = None,
        plazo: PlazoDeInscripcion | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._uow = uow
        self._user_repo = user_repository
        self._actividad = AvisosDeActividad(actividad)
        self._plazo = plazo
        self._buzon = buzon

    async def execute(
        self, request: ApproveLinkRequestsRequestDTO
    ) -> ApproveLinkRequestsResponseDTO:
        entraron: list[tuple[Enrollment, Aprobada]] = []
        async with self._uow:
            competition = await self._uow.competitions.find_by_id_for_update(
                CompetitionId(request.competition_id)
            )
            if competition is None or competition.creator_id != UserId(request.organizer_id):
                return ApproveLinkRequestsResponseDTO(approved=0)
            # Con la fila bloqueada se decide con lo de ahora: la ficha leída antes dejó en
            # la sesión sus rondas, sus equipos y su draft, como al entrar con el enlace
            self._uow.olvidar_lo_leido()
            # En bloque, solo con el torneo abierto al enlace (activo, en plazo, sin equipos
            # formados ni draft abierto); si no, no entra nadie: se deciden a mano
            if not await abierta_al_enlace(self._uow, self._plazo, competition):
                return ApproveLinkRequestsResponseDTO(approved=0)
            por_el_enlace = await self._por_el_enlace(competition.id, request.invite_link_id)
            for vista in por_el_enlace:
                # Releída con su fila bloqueada, como al aprobar a mano: pudo cancelarla
                solicitud = await self._uow.enrollments.find_by_id_for_update(vista.id)
                if solicitud is None or solicitud.status is not EnrollmentStatus.REQUESTED:
                    continue
                try:
                    hecho = await aprobar_la_inscripcion(
                        self._uow, self._user_repo, self._plazo, competition, solicitud
                    )
                except _NO_ENTRA_NADIE:
                    break
                except PerfilIncompletoError:
                    continue
                await self._uow.enrollments.update(solicitud)
                # A la base ya: la siguiente cuenta esta plaza como ocupada
                await self._uow.flush()
                entraron.append((solicitud, hecho))
            if entraron:
                cerradas = [i for _, h in entraron for i in h.sin_plaza.cerradas]
                esperaban = [i for _, h in entraron for i in h.sin_plaza.esperaban]
                deshechos = any(h.deshechos for _, h in entraron)
                await self._buzon.encola(
                    await numeros_de_los_invitados(
                        las_que_contaban(cerradas, esperaban),
                        self._user_repo,
                        tambien=los_que_organizan(competition)
                        if deshechos
                        else [competition.creator_id],
                    )
                )

        # Ya guardado, a Actividad: a cada una, «aceptado», como al aprobarla a mano
        for solicitud, hecho in entraron:
            await self._actividad.enrolled(competition, solicitud, accepted_request=True)
            await avisar_al_llenarse(self._actividad, competition, hecho.sin_plaza)
        if entraron:
            logger.info(
                "Competition %s: %d link requests approved on turning approval off",
                competition.id.value,
                len(entraron),
            )
        return ApproveLinkRequestsResponseDTO(approved=len(entraron))

    async def _por_el_enlace(
        self, competition_id: CompetitionId, link_id: UUID | None
    ) -> list[Enrollment]:
        """
        Las solicitudes que llegaron por un enlace (por `link_id`, si se dice), por orden
        de llegada (y su id).
        """
        solicitudes = await self._uow.enrollments.find_by_competition_and_status(
            competition_id, EnrollmentStatus.REQUESTED
        )
        return sorted(
            (
                s
                for s in solicitudes
                if s.joined_via_link_id is not None
                and (link_id is None or s.joined_via_link_id == link_id)
            ),
            key=lambda s: (s.created_at, str(s.id.value)),
        )
