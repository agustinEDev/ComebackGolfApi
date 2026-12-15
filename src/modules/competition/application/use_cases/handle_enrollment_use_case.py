"""
Caso de Uso: Manejar Solicitud de Inscripción (Handle Enrollment).

Permite al creador aprobar o rechazar una solicitud de inscripción.
"""

from src.modules.competition.application.dto.enrollment_dto import (
    HandleEnrollmentRequestDTO,
    HandleEnrollmentResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    EnrollmentNotFoundError,
    NotCreatorError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.aprobar_la_inscripcion import (
    aprobar_la_inscripcion,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.invitaciones_al_cerrar import (
    AlLlenarse,
    avisar_al_llenarse,
)
from src.modules.competition.application.services.numero_de_los_invitados import (
    las_que_contaban,
    numeros_de_los_invitados,
)
from src.modules.competition.application.services.numero_del_icono import los_que_organizan
from src.modules.competition.application.services.plazo_de_inscripcion import (
    PlazoDeInscripcion,
)
from src.modules.competition.application.services.retirar_la_invitacion import (
    InvitacionRetirada,
    avisar_de_las_retiradas,
)
from src.modules.competition.application.services.retirar_sus_invitaciones import (
    retirar_sus_invitaciones,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class InvalidActionError(Exception):
    """Excepción lanzada cuando la acción no es válida."""

    pass


class HandleEnrollmentUseCase:
    """
    Caso de uso para aprobar o rechazar solicitudes de inscripción.

    Orquesta:
    1. Validación de existencia del enrollment
    2. Validación de existencia de la competición
    3. Validación de que el solicitante es el creador
    4. Ejecución de la acción (approve/reject)
    5. Persistencia mediante UoW

    Reglas de negocio:
    - Solo el creador puede aprobar/rechazar
    - El enrollment debe estar en estado REQUESTED o INVITED
    - Las acciones válidas son APPROVE y REJECT
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        user_repository: UserRepositoryInterface,
        actividad: CompetitionActivityPublisherInterface | None = None,
        plazo: PlazoDeInscripcion | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        """
        Constructor.

        Args:
            uow: Unit of Work para gestionar transacciones
            actividad: Los avisos de Actividad (BE-2); sin el, no se avisa
            plazo: El plazo de inscripción (15 nov 2026); sin él, no se mira
        """
        self._uow = uow
        self._plazo = plazo
        # El número del icono, en la misma transacción que el cambio (ADR-063)
        self._buzon = buzon
        # Aprobar tambien exige el genero: la solicitud pudo ser de antes de la
        # regla, o quien la hizo pudo borrarlo luego (#710)
        self._user_repo = user_repository
        self._actividad = AvisosDeActividad(actividad)

    async def execute(
        self, request: HandleEnrollmentRequestDTO, creator_id: UserId, is_admin: bool = False
    ) -> HandleEnrollmentResponseDTO:
        """
        Ejecuta el caso de uso de manejo de inscripción.

        Args:
            request: DTO con enrollment_id y action (APPROVE/REJECT)
            creator_id: ID del usuario que ejecuta la acción (debe ser el creador)

        Returns:
            DTO con los datos de la inscripción actualizada

        Raises:
            EnrollmentNotFoundError: Si la inscripción no existe
            CompetitionNotFoundError: Si la competición no existe
            NotCreatorError: Si el solicitante no es el creador
            InvalidActionError: Si la acción no es válida
            EnrollmentStateError: Si la transición de estado no es válida
        """
        async with self._uow:
            enrollment_id = EnrollmentId(request.enrollment_id)

            # 1. Obtener enrollment
            enrollment = await self._uow.enrollments.find_by_id(enrollment_id)
            if not enrollment:
                raise EnrollmentNotFoundError(f"Inscripción no encontrada: {request.enrollment_id}")

            # 2. Obtener competición con bloqueo de fila (previene TOCTOU en validación de capacidad)
            competition = await self._uow.competitions.find_by_id_for_update(
                enrollment.competition_id
            )
            if not competition:
                raise CompetitionNotFoundError(
                    f"Competición no encontrada: {enrollment.competition_id}"
                )

            # 2b. Releerla ya con el bloqueo: si la competición empezó mientras se
            #     esperaba, la solicitud está rechazada y aprobarla la pisaría
            enrollment = await self._uow.enrollments.find_by_id_for_update(enrollment_id)
            if not enrollment:
                raise EnrollmentNotFoundError(f"Inscripción no encontrada: {request.enrollment_id}")

            # 3. Verificar que es el creador
            if not is_admin and competition.creator_id != creator_id:
                raise NotCreatorError(
                    "Solo el creador de la competición puede aprobar o rechazar inscripciones"
                )

            # 4. Ejecutar acción. Solo una solicitud se avisa como aceptada o
            #    rechazada: una invitación tiene su propio camino
            era_solicitud = enrollment.status == EnrollmentStatus.REQUESTED
            sin_plaza = AlLlenarse()
            deshechos = False
            retiradas: list[InvitacionRetirada] = []
            if request.action == "APPROVE":
                hecho = await aprobar_la_inscripcion(
                    self._uow, self._user_repo, self._plazo, competition, enrollment
                )
                sin_plaza, deshechos = hecho.sin_plaza, hecho.deshechos
            elif request.action == "REJECT":
                enrollment.rechazar_por_el_organizador()
                # Una invitación de antes no le readmite (ADR-066)
                retiradas = await retirar_sus_invitaciones(self._uow, self._user_repo, enrollment)
            else:
                raise InvalidActionError(
                    f"Acción no válida: {request.action}. Use 'APPROVE' o 'REJECT'"
                )

            # 5. Persistir cambios
            await self._uow.enrollments.update(enrollment)
            # Una solicitud menos por aprobar: el número del organizador; y si se llenó,
            # el de los invitados que se quedaron sin plaza (ADR-063), una vez
            await self._buzon.encola(
                await numeros_de_los_invitados(
                    [
                        *las_que_contaban(sin_plaza.cerradas, sin_plaza.esperaban),
                        # Y el del rechazado, si le contaba una invitación retirada (ADR-066)
                        *(r.invitacion for r in retiradas if r.contaba),
                    ],
                    self._user_repo,
                    # Equipos deshechos: los sobres de los capitanes (ADR-063)
                    tambien=[
                        *(
                            los_que_organizan(competition)
                            if deshechos
                            else [competition.creator_id]
                        ),
                        # Y el de quien tenía atada una personal, que se suelta (ADR-067)
                        *(r.soltada_de for r in retiradas if r.soltada_de is not None),
                    ],
                )
            )

        # 6. Ya guardado, a Actividad: aceptado (y sus amigos, si es público) o
        #    rechazado a mano (BE-2)
        if request.action == "APPROVE":
            await self._actividad.enrolled(competition, enrollment, accepted_request=era_solicitud)
            # Las que se quedaron sin plaza retiran su aviso (22 oct); a quien
            # esperaba, «no hubo plaza» (15 nov 2026)
            await avisar_al_llenarse(self._actividad, competition, sin_plaza)
        elif era_solicitud:
            await self._actividad.request_rejected(competition, enrollment)
        await avisar_de_las_retiradas(self._actividad, retiradas)

        # 7. Retornar DTO
        return HandleEnrollmentResponseDTO(
            id=enrollment.id.value,
            competition_id=enrollment.competition_id.value,
            user_id=enrollment.user_id.value,
            status=enrollment.status.value,
            updated_at=enrollment.updated_at,
        )
