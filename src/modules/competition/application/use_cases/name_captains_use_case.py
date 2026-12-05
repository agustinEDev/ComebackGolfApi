"""
Caso de Uso: Nombrar a los capitanes (BE #320).

Nadie quiere pulsar «cerrar inscripciones», pero nombrar a los capitanes si es
algo que el organizador quiere hacer, y es lo que de verdad congela la
plantilla: con las inscripciones abiertas, nombrarlos las cierra.
"""

from src.modules.competition.application.dto.competition_dto import (
    NameCaptainsRequestDTO,
    NameCaptainsResponseDTO,
)
from src.modules.competition.application.exceptions import (
    CompetitionNotFoundError,
    NotCompetitionCreatorError,
)
from src.modules.competition.application.ports.competition_activity_publisher_interface import (
    CompetitionActivityPublisherInterface,
)
from src.modules.competition.application.ports.lanzador_de_actualizaciones import (
    LanzadorDeActualizaciones,
)
from src.modules.competition.application.services.actualizaciones_de_handicaps import (
    ActualizacionesDeHandicaps,
)
from src.modules.competition.application.services.avisos_de_actividad import AvisosDeActividad
from src.modules.competition.application.services.invitaciones_al_cerrar import (
    en_espera_las_pendientes,
)
from src.modules.competition.application.services.numero_de_los_invitados import (
    invitados_de,
    las_que_contaban,
)
from src.modules.competition.application.services.numero_del_icono import (
    los_que_organizan,
    numeros_de_la_ronda,
)
from src.modules.competition.domain.entities.competition import CaptainNotEnrolledError
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.enrollment_status import EnrollmentStatus
from src.modules.user.application.ports.buzon_de_avisos_port import SIN_AVISOS, IBuzonDeAvisos
from src.modules.user.application.services.cuenta_activa import bloquea_la_cuenta_activa
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId

# El texto de la entidad para un capitán que no es un inscrito aprobado
_NO_INSCRITO = "Los capitanes tienen que ser jugadores inscritos y aprobados"


class NameCaptainsUseCase:
    """
    Caso de uso para nombrar a los dos capitanes de una competicion.

    Solo el creador o un administrador. Las reglas del nombramiento —dos
    inscritos aprobados distintos, en ACTIVE o CLOSED, sin equipos repartidos—
    son de la entidad: aqui se traen los datos de los otros agregados.

    Con un numero impar de inscritos se avisa y se deja seguir (decidido el 20
    sep): quedarse atascado la vispera es peor que un torneo desigual.
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        lanzador: LanzadorDeActualizaciones | None = None,
        actividad: CompetitionActivityPublisherInterface | None = None,
        *,
        usuarios: UserRepositoryInterface,
        buzon: IBuzonDeAvisos = SIN_AVISOS,
    ):
        """
        Constructor.

        Args:
            uow: Unit of Work para gestionar transacciones
            usuarios: Para bloquear las cuentas de los capitanes (activas) hasta guardar
        """
        self._uow = uow
        self._usuarios = usuarios
        # El número del icono, en la misma transacción que los capitanes (ADR-063)
        self._buzon = buzon
        # Los avisos de Actividad: las invitaciones que se cierran (22 oct 2026)
        self._actividad = AvisosDeActividad(actividad)
        # Nombrarlos con las inscripciones abiertas las cierra: también se
        # pregunta a la RFEG, como al cerrar con el botón (#251)
        self._actualizaciones = ActualizacionesDeHandicaps(uow, lanzador)

    async def execute(
        self, request: NameCaptainsRequestDTO, user_id: UserId, is_admin: bool = False
    ) -> NameCaptainsResponseDTO:
        """
        Nombra a los capitanes y, si las inscripciones siguen abiertas, las cierra.

        Args:
            request: La competicion y los dos capitanes
            user_id: Quien los nombra
            is_admin: Si es administrador

        Returns:
            Los capitanes, el estado y el aviso de numeros que no cuadran

        Raises:
            CompetitionNotFoundError: Si la competicion no existe
            NotCompetitionCreatorError: Si no es el creador ni admin
            CaptainNotEnrolledError: Si alguno no es un inscrito aprobado
            CaptainsLockedError: Si ya hay equipos repartidos
            CompetitionStateError: Si no esta en ACTIVE ni en CLOSED
            ValueError: Si es la misma persona
        """
        async with self._uow:
            # Con la fila bloqueada, como el cupo en handle_enrollment: una
            # inscripcion aprobada a la vez se colaria en el recuento y en el
            # aviso, y entraria despues de cerrar
            competition_id = CompetitionId(request.competition_id)
            competition = await self._uow.competitions.find_by_id_for_update(competition_id)
            if not competition:
                raise CompetitionNotFoundError(
                    f"No existe competición con ID {request.competition_id}"
                )
            if not is_admin and not competition.is_creator(user_id):
                raise NotCompetitionCreatorError("Solo el creador puede nombrar a los capitanes")

            team_a = UserId(request.team_a_captain_id)
            team_b = UserId(request.team_b_captain_id)
            aprobados = {
                e.user_id
                for e in await self._uow.enrollments.find_by_competition_and_status(
                    competition_id, EnrollmentStatus.APPROVED
                )
            }
            reparto = await self._uow.team_assignments.find_by_competition(competition_id)
            estaba = competition.status
            # Los de antes: si se cambian, sus sobres se van con ellos
            organizaban = los_que_organizan(competition)
            competition.name_captains(
                team_a, team_b, approved_player_ids=aprobados, has_teams=reparto is not None
            )
            # Sus cuentas, activas y bloqueadas hasta guardar (ADR-059), tras todas las
            # validaciones (el tipo, el estado, los inscritos) y justo antes de guardar: una
            # desactivada no se nombra, con el texto de un no inscrito, y lo cambiado en la
            # entidad se deshace con la transacción
            for capitan in (team_a, team_b):
                await bloquea_la_cuenta_activa(
                    self._usuarios, capitan, si_no=CaptainNotEnrolledError, mensaje=_NO_INSCRITO
                )
            await self._uow.competitions.update(competition)
            # Nombrarlos cierra la inscripción: las pendientes esperan a que se
            # reabra (P1, 15 nov 2026), y la actualización de hándicaps con la RFEG (#251)
            actualizacion = None
            en_espera = []
            if estaba != competition.status:
                en_espera = await en_espera_las_pendientes(self._uow, competition_id)
                actualizacion = await self._actualizaciones.al_cerrar(competition_id)
            # El organizador y los capitanes, los de antes y los de ahora (sus sobres), y
            # los invitados que esperan (ya no les cuenta), una vez (ADR-063)
            await self._buzon.encola(
                numeros_de_la_ronda(
                    competition,
                    tambien=organizaban
                    | await invitados_de(las_que_contaban(en_espera), self._usuarios),
                )
            )

        self._actualizaciones.lanzar(actualizacion)
        await self._actividad.invitations_closed(en_espera)

        return NameCaptainsResponseDTO(
            id=competition.id.value,
            status=competition.status.value,
            team_a_captain_id=team_a.value,
            team_b_captain_id=team_b.value,
            total_players=len(aprobados),
            uneven_teams=len(aprobados) % 2 != 0,
        )
