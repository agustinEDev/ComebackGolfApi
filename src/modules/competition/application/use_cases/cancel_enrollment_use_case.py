"""
Caso de Uso: Cancelar Inscripción (Cancel Enrollment).

Permite a un jugador cancelar su solicitud de inscripción o declinar una invitación.
"""

from src.modules.competition.application.dto.enrollment_dto import (
    CancelEnrollmentRequestDTO,
    CancelEnrollmentResponseDTO,
)
from src.modules.competition.application.exceptions import EnrollmentNotFoundError
from src.modules.competition.application.services.numero_del_icono import (
    los_que_organizan,
    numeros_de,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.value_objects.user_id import UserId


class NotOwnerError(Exception):
    """Excepción lanzada cuando el usuario no es el dueño de la inscripción."""

    pass


class CancelEnrollmentUseCase:
    """
    Caso de uso para cancelar una solicitud de inscripción.

    Orquesta:
    1. Validación de existencia del enrollment
    2. Validación de que el solicitante es el dueño
    3. Ejecución de la cancelación
    4. Persistencia mediante UoW

    Reglas de negocio:
    - Solo el dueño del enrollment puede cancelarlo
    - Solo se puede cancelar desde estados REQUESTED o INVITED
    - Una vez aprobado, debe usar withdraw en su lugar
    """

    def __init__(self, uow: CompetitionUnitOfWorkInterface, buzon: IBuzonDeAvisos = SIN_AVISOS):
        """
        Constructor.

        Args:
            uow: Unit of Work para gestionar transacciones
            buzon: El número del icono, en la misma transacción (ADR-063)
        """
        self._uow = uow
        self._buzon = buzon

    async def execute(
        self, request: CancelEnrollmentRequestDTO, user_id: UserId
    ) -> CancelEnrollmentResponseDTO:
        """
        Ejecuta el caso de uso de cancelación de inscripción.

        Args:
            request: DTO con enrollment_id y reason opcional
            user_id: ID del usuario que ejecuta la acción (debe ser el dueño)

        Returns:
            DTO con los datos de la inscripción cancelada

        Raises:
            EnrollmentNotFoundError: Si la inscripción no existe
            NotOwnerError: Si el solicitante no es el dueño
            EnrollmentStateError: Si no se puede cancelar desde el estado actual
        """
        async with self._uow:
            enrollment_id = EnrollmentId(request.enrollment_id)

            # 1. Obtener enrollment
            enrollment = await self._uow.enrollments.find_by_id(enrollment_id)
            if not enrollment:
                raise EnrollmentNotFoundError(f"Inscripción no encontrada: {request.enrollment_id}")

            # 2. Verificar que es el dueño
            if enrollment.user_id != user_id:
                raise NotOwnerError("Solo puedes cancelar tu propia inscripción")

            # 3. Cancelar (la entidad valida el estado)
            enrollment.cancel()

            # 4. Persistir cambios
            await self._uow.enrollments.update(enrollment)
            # Una solicitud menos: el número de quien la cancela y del organizador
            competition = await self._uow.competitions.find_by_id(enrollment.competition_id)
            organizan = los_que_organizan(competition) if competition is not None else set()
            await self._buzon.encola(numeros_de({enrollment.user_id} | organizan))

        # 6. Retornar DTO
        return CancelEnrollmentResponseDTO(
            id=enrollment.id.value,
            competition_id=enrollment.competition_id.value,
            user_id=enrollment.user_id.value,
            status=enrollment.status.value,
            updated_at=enrollment.updated_at,
        )
