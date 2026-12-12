"""Caso de Uso: Al apagar «aprobar cada entrada», las solicitudes del enlace entran solas."""

import logging
from uuid import UUID

from src.modules.competition.application.dto.invite_link_entry_dto import (
    ApproveLinkRequestsRequestDTO,
    ApproveLinkRequestsResponseDTO,
)
from src.modules.competition.application.exceptions import CompetitionFullError
from src.modules.competition.application.ports.bloqueos_con_el_organizador_port import (
    IBloqueosConElOrganizador,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.aprobar_la_inscripcion import (
    aprobar_la_inscripcion,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.genero_obligatorio import (
    PerfilIncompletoError,
)
from src.modules.competition.application.services.invitaciones_al_cerrar import (
    AlLlenarse,
    avisar_al_llenarse,
)
from src.modules.competition.application.services.numero_de_los_invitados import (
    las_que_contaban,
    numeros_de_los_invitados,
)
from src.modules.competition.application.services.plazo_de_inscripcion import (
    PlazoDeInscripcion,
)
from src.modules.competition.application.services.puerta_del_enlace import abierta_al_enlace
from src.modules.competition.domain.entities.enrollment import Enrollment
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


class ApproveLinkRequestsUseCase:
    """
    El organizador apagó «aprobar cada entrada» en un enlace de su torneo (ADR-066): con el
    torneo abierto al enlace, las solicitudes que llegaron por ese enlace entran por orden
    de llegada mientras quepan, con las reglas de aprobar una a mano
    (`aprobar_la_inscripcion`). Se salta (sigue pendiente, para decidirla a mano) a quien le
    falta perfil, tiene un bloqueo con el organizador o la cuenta desactivada; sin sitio,
    se para y las demás siguen pendientes.

    Va en la transacción de quien la llama (el cambio del interruptor, con la fila del
    enlace bloqueada) y con la competición bloqueada, como aprobar a mano. A cada una,
    «aceptado», como al aprobarla; al organizador, solo su número (lo hace él mismo).
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        user_repository: UserRepositoryInterface,
        bloqueos: IBloqueosConElOrganizador,
        actividad: CompetitionActivityPublisherInterface | None = None,
        plazo: PlazoDeInscripcion | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._uow = uow
        self._user_repo = user_repository
        self._bloqueos = bloqueos
        self._actividad = AvisosDeActividad(actividad)
        self._plazo = plazo
        self._buzon = buzon

    async def execute(
        self, request: ApproveLinkRequestsRequestDTO
    ) -> ApproveLinkRequestsResponseDTO:
        entraron: list[tuple[Enrollment, AlLlenarse]] = []
        async with self._uow:
            competition = await self._uow.competitions.find_by_id_for_update(
                CompetitionId(request.competition_id)
            )
            if competition is None or competition.creator_id != UserId(request.organizer_id):
                return ApproveLinkRequestsResponseDTO()
            # Con la fila bloqueada se decide con lo de ahora: la ficha leída antes dejó en
            # la sesión sus rondas, sus equipos y su draft, como al entrar con el enlace
            self._uow.olvidar_lo_leido()
            # En bloque, solo con el torneo abierto al enlace (activo, en plazo, sin equipos
            # formados ni draft abierto); si no, no entra nadie: se deciden a mano. Por eso
            # aprobar no deshace equipos ni choca con el plazo o el draft aquí
            if not await abierta_al_enlace(self._uow, self._plazo, competition):
                return ApproveLinkRequestsResponseDTO()
            bloqueados = await self._bloqueos.bloqueados_con(competition.creator_id)
            for vista in await self._por_el_enlace(competition.id, request.invite_link_id):
                # Releída con su fila bloqueada, como al aprobar a mano: pudo cancelarla
                solicitud = await self._uow.enrollments.find_by_id_for_update(vista.id)
                if solicitud is None or solicitud.status is not EnrollmentStatus.REQUESTED:
                    continue
                if not await self._puede_entrar(solicitud.user_id, bloqueados):
                    continue
                try:
                    hecho = await aprobar_la_inscripcion(
                        self._uow, self._user_repo, self._plazo, competition, solicitud
                    )
                except CompetitionFullError:
                    break
                except PerfilIncompletoError:
                    continue
                await self._uow.enrollments.update(solicitud)
                # A la base ya: la siguiente cuenta esta plaza como ocupada
                await self._uow.flush()
                entraron.append((solicitud, hecho.sin_plaza))
            if entraron:
                await self._buzon.encola(
                    await numeros_de_los_invitados(
                        las_que_contaban(
                            [i for _, s in entraron for i in s.cerradas],
                            [i for _, s in entraron for i in s.esperaban],
                        ),
                        self._user_repo,
                        tambien=[competition.creator_id],
                    )
                )

        if entraron:
            # Auditoría: quién entró, por qué enlace y de qué torneo (solo ids)
            logger.info(
                "Competition %s: link %s requests approved on turning approval off: %s",
                competition.id.value,
                request.invite_link_id,
                ", ".join(f"{e.id.value} (user {e.user_id.value})" for e, _ in entraron),
            )
        # Ya guardado, a Actividad: a cada una, «aceptado», como al aprobarla a mano
        for solicitud, sin_plaza in entraron:
            await self._actividad.enrolled(competition, solicitud, accepted_request=True)
            await avisar_al_llenarse(self._actividad, competition, sin_plaza)
        return ApproveLinkRequestsResponseDTO(user_ids=[e.user_id.value for e, _ in entraron])

    async def _puede_entrar(self, user_id: UserId, bloqueados: set[UserId]) -> bool:
        """Sin bloqueo con el organizador y con la cuenta activa, como al entrar."""
        if user_id in bloqueados:
            return False
        usuario = await self._user_repo.find_by_id(user_id)
        return usuario is not None and usuario.is_active

    async def _por_el_enlace(
        self, competition_id: CompetitionId, link_id: UUID
    ) -> list[Enrollment]:
        """Las solicitudes que llegaron por ese enlace, por orden de llegada (y su id)."""
        solicitudes = await self._uow.enrollments.find_by_competition_and_status(
            competition_id, EnrollmentStatus.REQUESTED
        )
        return sorted(
            (s for s in solicitudes if s.joined_via_link_id == link_id),
            key=lambda s: (s.created_at, str(s.id.value)),
        )
