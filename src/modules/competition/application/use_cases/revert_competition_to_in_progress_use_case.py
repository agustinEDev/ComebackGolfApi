"""
Caso de Uso: Revertir Competition finalizada a IN_PROGRESS.

Permite reabrir un torneo COMPLETED para, por ejemplo, añadir una ronda
adicional. Solo el creador puede realizar esta acción. No modifica rounds
ni matches existentes: los partidos ya completados permanecen intactos.
"""

from src.modules.competition.application.dto.competition_dto import (
    RevertCompetitionToInProgressRequestDTO,
    RevertCompetitionToInProgressResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    NotCompetitionCreatorError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.numero_del_icono import numeros_de_la_competicion
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.value_objects.user_id import UserId


class RevertCompetitionToInProgressUseCase:
    """
    Caso de uso para revertir una competición finalizada a IN_PROGRESS.

    Transición: COMPLETED → IN_PROGRESS
    Efecto: El creador puede seguir gestionando el torneo (p.ej. añadir una ronda)

    Restricciones:
    - Solo se puede revertir desde estado COMPLETED
    - Solo el creador puede revertir
    - La competición debe existir
    - No modifica rounds ni matches existentes

    Orquesta:
    1. Buscar la competición por ID
    2. Verificar que el usuario sea el creador
    3. Revertir la competición (delega validación de estado a la entidad)
    4. Persistir cambios
    5. Commit de la transacción
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        actividad: CompetitionActivityPublisherInterface | None = None,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        self._uow = uow
        # En juego otra vez: el número de todos, en la misma transacción (ADR-063)
        self._buzon = buzon
        # Los avisos de Actividad (BE-2); sin el, no se avisa
        self._actividad = AvisosDeActividad(actividad)

    async def execute(
        self,
        request: RevertCompetitionToInProgressRequestDTO,
        user_id: UserId,
        is_admin: bool = False,
    ) -> RevertCompetitionToInProgressResponseDTO:
        """
        Ejecuta el caso de uso de reversión de competición a IN_PROGRESS.

        Args:
            request: DTO con el ID de la competición a revertir
            user_id: ID del usuario que solicita la reversión

        Returns:
            DTO con datos de la competición revertida

        Raises:
            CompetitionNotFoundError: Si la competición no existe
            NotCompetitionCreatorError: Si el usuario no es el creador
            CompetitionStateError: Si la transición de estado no es válida
        """
        async with self._uow:
            # 1. Buscar la competición
            competition_id = CompetitionId(request.competition_id)
            competition = await self._uow.competitions.find_by_id(competition_id)

            if not competition:
                raise CompetitionNotFoundError(
                    f"No existe competición con ID {request.competition_id}"
                )

            # 2. Verificar que el usuario sea el creador
            if not is_admin and not competition.is_creator(user_id):
                raise NotCompetitionCreatorError("Solo el creador puede revertir la competición")

            # 3. Revertir la competición (la entidad valida la transición)
            competition.revert_to_in_progress()

            # 4. Persistir cambios
            await self._uow.competitions.update(competition)
            await self._buzon.encola(await numeros_de_la_competicion(self._uow, competition))

        # 5. Ya guardada: su clasificacion final deja de valer en Actividad; al
        #    volver a cerrarla sale la nueva (BE-2)
        await self._actividad.reopened(competition.id)

        # 6. Retornar DTO de respuesta
        return RevertCompetitionToInProgressResponseDTO(
            id=competition.id.value,
            status=competition.status.value,
            reverted_at=competition.updated_at,
        )
