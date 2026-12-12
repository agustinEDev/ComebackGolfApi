"""
Vista de competiciones: lo que devuelven las rutas tras escribir, la ficha y los listados.

Antes cada ruta, después de su caso de uso, volvía a leer la competición con el
repositorio y la pasaba por el mapper; la ficha además buscaba la invitación
pendiente de quien mira y hasta dónde ve los inscritos. Ahora se pide aquí, y la
ruta no toca la unidad de trabajo (fase 5 del plan de calidad).
"""

from src.modules.competition.application.dto.competition_dto import (
    CompetitionResponseDTO,
    LimitedCompetitionCardDTO,
    MyPendingInvitationDTO,
)
from src.modules.competition.application.exceptions import CompetitionNotFoundError
from src.modules.competition.application.mappers.competition_mapper import CompetitionDTOMapper
from src.modules.competition.application.ports.competition_timezone import ICompetitionTimezone
from src.modules.competition.application.services.enrollment_opener import EnrollmentOpener
from src.modules.competition.application.services.invitacion_de_la_ficha import (
    invitacion_pendiente,
    se_le_ofrece_aceptar,
)
from src.modules.competition.application.services.listado_de_competiciones import (
    ListadoDeCompeticiones,
)
from src.modules.competition.application.services.quien_ve_la_privada import la_ve
from src.modules.competition.application.services.quien_ve_los_inscritos import (
    VISIBILIDAD_DE_LOS_INSCRITOS,
    alcance_de,
)
from src.modules.competition.domain.entities.competition import Competition
from src.modules.competition.domain.entities.enrollment import Enrollment
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.competition.domain.value_objects.visibility import Visibility
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class VistaDeCompeticionUseCase:
    """La competición como la ve quien la pide, leída en el momento."""

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        zona_del_campo: ICompetitionTimezone | None = None,
    ) -> None:
        """
        Args:
            uow: Unidad de trabajo de competiciones.
            user_uow: La de usuarios, para los datos del creador.
            zona_del_campo: Para abrir las inscripciones a su hora al mirar la ficha; sin
                ella, la apertura programada no se dispara (BE #319)
        """
        self._uow = uow
        self._user_uow = user_uow
        self._zona_del_campo = zona_del_campo

    async def de(
        self, competition_id: CompetitionId, quien: UserId, *, es_admin: bool = False
    ) -> CompetitionResponseDTO:
        """
        La competición con lo que depende de quien mira (si es su creador, su inscripción).

        Raises:
            CompetitionNotFoundError: Si no existe (también si se borró justo después
                de escribirla).
        """
        async with self._uow, self._user_uow:
            competition = await self._lee(competition_id)
            return await CompetitionDTOMapper.to_response_dto(
                competition, quien, self._uow, self._user_uow, is_admin=es_admin
            )

    async def ficha(
        self,
        competition_id: CompetitionId,
        quien: UserId,
        *,
        es_admin: bool = False,
        email: str | None = None,
    ) -> CompetitionResponseDTO:
        """
        Lo de `de`, más la invitación pendiente de quien mira y lo que ve de los inscritos.

        La invitación va solo si aceptarla puede salir bien (27 oct 2026). Lo que ve
        de los inscritos va para que la ficha no lo adivine comparando la lista con el
        número (/code-review del front); la invitación ya está leída, y quien organiza
        lo resuelve la regla antes.

        Raises:
            CompetitionNotFoundError: Si no existe.
        """
        async with self._uow, self._user_uow:
            competition = await self._lee(competition_id)
            # La regla antes que nada (11 dic 2026): a quien no la ve, ni se le abren las
            # inscripciones ni se le monta la ficha. Con lo que lee, que luego no se repite
            leida = not (
                competition.visibility is Visibility.PUBLIC
                or es_admin
                or competition.is_creator(quien)
            )
            suya = (
                await self._uow.enrollments.find_by_user_and_competition(quien, competition.id)
                if leida
                else None
            )
            pendiente = await invitacion_pendiente(
                self._uow, competition, quien, email, ahora_utc_sin_zona()
            )
            if not await la_ve(
                self._uow,
                competition,
                quien,
                es_admin=es_admin,
                email=email,
                su_inscripcion=suya,
                inscripcion_leida=leida,
                invitacion=pendiente,
            ):
                raise CompetitionNotFoundError(
                    f"No existe competición con ID {competition_id.value}"
                )
            # Mirarla puede abrirla, si ya le tocaba (BE #319)
            await EnrollmentOpener.abrir_las_que_toquen(
                [competition], self._uow, self._zona_del_campo
            )
            dto = await CompetitionDTOMapper.to_response_dto(
                competition,
                quien,
                self._uow,
                self._user_uow,
                is_admin=es_admin,
                su_inscripcion=suya,
                inscripcion_leida=leida,
            )
            if pendiente is not None and se_le_ofrece_aceptar(
                competition, pendiente, inscrito=dto.user_enrollment_status is not None
            ):
                dto.my_pending_invitation = MyPendingInvitationDTO(
                    id=pendiente.id.value, expires_at=pendiente.expires_at
                )
            alcance = await alcance_de(
                self._uow,
                competition,
                quien,
                es_admin=es_admin,
                email=email,
                invitado=None if competition.is_creator(quien) else pendiente is not None,
            )
            dto.enrolled_visibility = VISIBILIDAD_DE_LOS_INSCRITOS[alcance]
            return dto

    async def de_varias(
        self,
        listado: ListadoDeCompeticiones,
        quien: UserId,
        *,
        es_admin: bool = False,
    ) -> list[CompetitionResponseDTO | LimitedCompetitionCardDTO]:
        """
        Las de un listado, en el mismo orden: los campos de todas en una sola lectura (FE
        #846). La regla común ya la aplicó el listado (ADR-066), y no se repite: las que
        trae con su solicitud (`listado.solicitudes`) van como tarjeta reducida.
        """
        competiciones, solicitudes = listado.competiciones, listado.solicitudes
        async with self._uow, self._user_uow:
            enteras = [c for c in competiciones if c.id not in solicitudes]
            dtos = await CompetitionDTOMapper.to_response_dtos(
                enteras, quien, self._uow, self._user_uow, is_admin=es_admin
            )
            de_cada: dict[CompetitionId, CompetitionResponseDTO | LimitedCompetitionCardDTO] = {
                c.id: dto for c, dto in zip(enteras, dtos, strict=True)
            }
            con_solicitud = [c for c in competiciones if c.id in solicitudes]
            if con_solicitud:
                cuentas = await self._user_uow.users.find_by_ids(
                    list({c.creator_id for c in con_solicitud})
                )
                nombres = {u.id: u.display_name for u in cuentas}
                for c in con_solicitud:
                    de_cada[c.id] = _tarjeta_de_solicitud(
                        c, solicitudes[c.id], nombres.get(c.creator_id)
                    )
            return [de_cada[c.id] for c in competiciones]

    async def _lee(self, competition_id: CompetitionId) -> Competition:
        """La competición, o CompetitionNotFoundError. Con el `uow` abierto."""
        competition = await self._uow.competitions.find_by_id(competition_id)
        if competition is None:
            raise CompetitionNotFoundError(f"No existe competición con ID {competition_id.value}")
        return competition


def _tarjeta_de_solicitud(
    competition: Competition, solicitud: Enrollment, organizador: str | None
) -> LimitedCompetitionCardDTO:
    """Lo de la vista previa del enlace y su solicitud: nada de dentro (ADR-066)."""
    return LimitedCompetitionCardDTO(
        id=competition.id.value,
        name=str(competition.name),
        organizer_name=organizador,
        start_date=competition.dates.start_date,
        end_date=competition.dates.end_date,
        tournament_type=competition.tournament_type.value,
        status=competition.status.value,
        visibility=competition.visibility.value,
        user_enrollment_status=solicitud.status.value,
        my_enrollment_id=solicitud.id.value,
    )
