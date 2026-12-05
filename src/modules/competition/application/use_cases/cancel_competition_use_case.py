"""
Caso de Uso: Cancelar Competition.

Permite cancelar una competición (cualquier estado → CANCELLED).
Solo el creador puede realizar esta acción.
Es una cancelación lógica, no se elimina físicamente.
"""

from src.modules.competition.application.dto.competition_dto import (
    CancelCompetitionRequestDTO,
    CancelCompetitionResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    NotCompetitionCreatorError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.invitaciones_al_cerrar import (
    al_cancelar,
)
from src.modules.competition.application.services.numero_de_los_invitados import (
    invitados_de,
    las_que_contaban,
)
from src.modules.competition.application.services.numero_del_icono import (
    numeros_de_la_competicion,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId


class CancelCompetitionUseCase:
    """
    Caso de uso para cancelar una competición.

    Transición: cualquier estado (excepto finales) → CANCELLED
    Efecto: Cancelación lógica, se mantiene el registro histórico

    Restricciones:
    - No se puede cancelar si ya está en estado final (COMPLETED/CANCELLED)
    - Solo el creador puede cancelar
    - La competición debe existir

    Use cases típicos:
    - Cancelar por mal tiempo
    - Cancelar por falta de participantes
    - Cancelar por razones organizativas

    Orquesta:
    1. Buscar la competición por ID
    2. Verificar que el usuario sea el creador
    3. Cancelar la competición (delega validación de estado a la entidad)
    4. Persistir cambios
    5. Commit de la transacción
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        actividad: CompetitionActivityPublisherInterface | None = None,
        *,
        usuarios: UserRepositoryInterface,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        """
        Constructor.

        Args:
            uow: Unit of Work para gestionar transacciones
            actividad: Los avisos de Actividad (BE-2); sin el, no se avisa
            usuarios: Las cuentas con el correo de una invitación verificado (F-07)
            buzon: El número del icono, en la misma transacción (ADR-063)
        """
        self._uow = uow
        self._usuarios = usuarios
        self._buzon = buzon
        self._actividad = AvisosDeActividad(actividad)

    async def execute(
        self, request: CancelCompetitionRequestDTO, user_id: UserId, is_admin: bool = False
    ) -> CancelCompetitionResponseDTO:
        """
        Ejecuta el caso de uso de cancelación de competición.

        Args:
            request: DTO con el ID y razón opcional de cancelación
            user_id: ID del usuario que solicita cancelar

        Returns:
            DTO con datos de la competición cancelada

        Raises:
            CompetitionNotFoundError: Si la competición no existe
            NotCompetitionCreatorError: Si el usuario no es el creador
            CompetitionStateError: Si la transición de estado no es válida
        """
        async with self._uow:
            # 1. Buscar la competición
            competition_id = CompetitionId(request.competition_id)
            # Bloqueada: una espera o una asignación a la vez no se cuela en una
            # competición recién cancelada (#251)
            competition = await self._uow.competitions.find_by_id_for_update(competition_id)

            if not competition:
                raise CompetitionNotFoundError(
                    f"No existe competición con ID {request.competition_id}"
                )

            # 2. Verificar que el usuario sea el creador
            if not is_admin and not competition.is_creator(user_id):
                raise NotCompetitionCreatorError("Solo el creador puede cancelar la competición")

            # 3. Cancelar la competición (la entidad valida la transición)
            competition.cancel()

            # Sin listas de espera: ya no se juega (#251)
            await self._uow.esperas.vaciar(competition.id)

            # Las invitaciones que esperaban a que se reabriera, y las pendientes
            # aunque siguiera abierta, sin plaza (P3, 15 nov 2026)
            invitaciones = await al_cancelar(self._uow, competition.id)

            # 4. Persistir cambios
            await self._uow.competitions.update(competition)

            # 4b. El número del icono: organizador, capitanes, inscritos y los invitados
            #     cuyas invitaciones se cierran, una vez (ADR-063)
            await self._buzon.encola(
                await numeros_de_la_competicion(
                    self._uow,
                    competition,
                    tambien=await invitados_de(
                        las_que_contaban(invitaciones.tocadas), self._usuarios
                    ),
                )
            )

        # 5. Ya guardada: nadie sigue apuntado a ella en Actividad (BE-2)
        await self._actividad.cancelled(competition.id)
        # Las pendientes ya no se pueden aceptar: fuera su aviso de invitado, y a cada
        # invitado que se quedó sin plaza, «no hubo plaza» (P3)
        await self._actividad.invitations_closed(invitaciones.tocadas)
        await self._actividad.invitations_no_place(competition, invitaciones.sin_plaza)

        # 6. Retornar DTO de respuesta
        return CancelCompetitionResponseDTO(
            id=competition.id.value,
            status=competition.status.value,
            reason=request.reason,
            cancelled_at=competition.updated_at,
        )
