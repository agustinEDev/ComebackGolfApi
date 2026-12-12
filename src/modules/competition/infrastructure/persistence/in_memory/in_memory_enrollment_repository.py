"""In-Memory Enrollment Repository para testing."""

from collections.abc import Callable
from datetime import datetime

from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.repositories.enrollment_repository_interface import (
    EnrollmentRepositoryInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.competition_status import CompetitionStatus
from src.modules.competition.domain.value_objects.enrollment_id import EnrollmentId
from src.modules.competition.domain.value_objects.enrollment_status import (
    EnrollmentStatus,
)
from src.modules.user.domain.value_objects.user_id import UserId


def _pagina(enrollments: list, limit: int | None, offset: int) -> list:
    """La misma semántica que SQLAlchemy: sin límite (None) devuelve todas."""
    return enrollments[offset:] if limit is None else enrollments[offset : offset + limit]


class InMemoryEnrollmentRepository(EnrollmentRepositoryInterface):
    """
    Implementación en memoria del repositorio de inscripciones para testing.
    """

    def __init__(
        self,
        estado_de_la_competicion: Callable[[CompetitionId], CompetitionStatus | None] | None = None,
    ):
        self._enrollments: dict[EnrollmentId, Enrollment] = {}
        # El estado de cada competición, para el borrado de cuentas (ADR-059). Sin él (el
        # repositorio suelto), toda competición cuenta como viva
        self._estado_de_la_competicion = estado_de_la_competicion

    def quitado_en(self, competition_id: CompetitionId, user_id: UserId) -> datetime | None:
        """Cuándo le quitó o rechazó el organizador en esa competición, si lo hizo (ADR-066)."""
        return next(
            (
                e.removed_at
                for e in self._enrollments.values()
                if e.competition_id == competition_id and e.user_id == user_id
            ),
            None,
        )

    async def add(self, enrollment: Enrollment) -> None:
        """Agrega una nueva inscripción."""
        self._enrollments[enrollment.id] = enrollment

    async def update(self, enrollment: Enrollment) -> None:
        """Actualiza una inscripción existente."""
        if enrollment.id in self._enrollments:
            self._enrollments[enrollment.id] = enrollment

    async def save(self, enrollment: Enrollment) -> None:
        """Guarda o actualiza una inscripción (alias para compatibilidad)."""
        self._enrollments[enrollment.id] = enrollment

    async def find_by_id(self, enrollment_id: EnrollmentId) -> Enrollment | None:
        """Busca una inscripción por su ID."""
        return self._enrollments.get(enrollment_id)

    async def find_by_id_for_update(self, enrollment_id: EnrollmentId) -> Enrollment | None:
        # En memoria no hay nada que bloquear: lo guardado ya es lo último
        return self._enrollments.get(enrollment_id)

    async def find_by_competition_and_status(
        self,
        competition_id: CompetitionId,
        status: EnrollmentStatus,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Enrollment]:
        """Busca inscripciones de una competición con un estado específico."""
        enrollments = [
            enr
            for enr in self._enrollments.values()
            if enr.competition_id == competition_id and enr.status == status
        ]
        return _pagina(enrollments, limit, offset)

    async def find_by_competition(
        self, competition_id: CompetitionId, limit: int | None = None, offset: int = 0
    ) -> list[Enrollment]:
        """Busca todas las inscripciones de una competición."""
        enrollments = [
            enr for enr in self._enrollments.values() if enr.competition_id == competition_id
        ]
        return _pagina(enrollments, limit, offset)

    async def find_by_user(
        self, user_id: UserId, limit: int | None = None, offset: int = 0
    ) -> list[Enrollment]:
        """Busca todas las inscripciones de un usuario."""
        enrollments = [enr for enr in self._enrollments.values() if enr.user_id == user_id]
        return _pagina(enrollments, limit, offset)

    async def count_approved(self, competition_id: CompetitionId) -> int:
        """Cuenta el número de inscripciones aprobadas (nuevo nombre de método)."""
        return sum(
            1
            for enr in self._enrollments.values()
            if enr.competition_id == competition_id and enr.status == EnrollmentStatus.APPROVED
        )

    async def count_approved_by_competition(self, competition_id: CompetitionId) -> int:
        """Alias para count_approved."""
        return await self.count_approved(competition_id)

    async def find_open_enrollments_in_unfinished_competitions(
        self, user_id: UserId
    ) -> list[tuple[CompetitionId, EnrollmentStatus]]:
        return [
            (e.competition_id, e.status)
            for e in self._enrollments.values()
            if e.user_id == user_id
            and not e.status.is_final()
            and not _acabada(self._estado_de_la_competicion, e.competition_id)
        ]

    async def count_active_by_user(self, user_id: UserId) -> int:
        """Cuenta el número de inscripciones activas (APPROVED/REQUESTED) de un usuario."""
        return sum(
            1
            for enr in self._enrollments.values()
            if enr.user_id == user_id
            and enr.status in [EnrollmentStatus.APPROVED, EnrollmentStatus.REQUESTED]
        )

    async def find_by_user_and_competition(
        self, user_id: UserId, competition_id: CompetitionId
    ) -> Enrollment | None:
        """Busca una inscripción específica de un usuario en una competición."""
        for enr in self._enrollments.values():
            if enr.user_id == user_id and enr.competition_id == competition_id:
                return enr
        return None

    async def find_by_user_ids_and_competition(
        self, user_ids: list[UserId], competition_id: CompetitionId
    ) -> list[Enrollment]:
        """Busca las inscripciones de un conjunto conocido de usuarios en una competición."""
        wanted = set(user_ids)
        return [
            enr
            for enr in self._enrollments.values()
            if enr.competition_id == competition_id and enr.user_id in wanted
        ]

    async def count_pending(self, competition_id: CompetitionId) -> int:
        """Cuenta el número de inscripciones pendientes (REQUESTED)."""
        return sum(
            1
            for enr in self._enrollments.values()
            if enr.competition_id == competition_id and enr.status == EnrollmentStatus.REQUESTED
        )

    async def delete(self, enrollment_id: EnrollmentId) -> None:
        """Elimina una inscripción por su ID."""
        if enrollment_id in self._enrollments:
            del self._enrollments[enrollment_id]

    async def find_all(self) -> list[Enrollment]:
        """Retorna todas las inscripciones."""
        return list(self._enrollments.values())


def _acabada(
    estado_de: Callable[[CompetitionId], CompetitionStatus | None] | None,
    competition_id: CompetitionId,
) -> bool:
    """Si la competición terminó o se canceló. Sin saberlo, no: cuenta como viva."""
    estado = estado_de(competition_id) if estado_de is not None else None
    return estado in (CompetitionStatus.COMPLETED, CompetitionStatus.CANCELLED)
