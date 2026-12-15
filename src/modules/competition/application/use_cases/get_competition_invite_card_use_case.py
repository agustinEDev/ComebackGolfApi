"""Caso de Uso: lo que enseña de un torneo su enlace de invitación (ADR-066)."""

from uuid import UUID

from src.modules.competition.application.dto.invite_link_entry_dto import (
    CompetitionInviteCardDTO,
    GetCompetitionInviteCardRequestDTO,
    PersonalInvitationSlotDTO,
)
from src.modules.competition.application.exceptions import CompetitionNotFoundError
from src.modules.competition.application.services.cupo_de_la_competicion import manda_el_maximo
from src.modules.competition.application.services.entrada_aprobada import su_correo_verificado
from src.modules.competition.application.services.entrada_cerrada_para_el import cerrada_para_el
from src.modules.competition.application.services.invitado_por_el_organizador import (
    invitado_por_el_organizador,
)
from src.modules.competition.application.services.plazo_de_inscripcion import PlazoDeInscripcion
from src.modules.competition.application.services.puerta_del_enlace import (
    abierta_a_la_invitacion,
    abierta_al_enlace,
)
from src.modules.competition.domain.repositories.competition_unit_of_work_interface import (
    CompetitionUnitOfWorkInterface,
)
from src.modules.competition.domain.value_objects.competition_id import CompetitionId
from src.modules.user.domain.repositories.user_repository_interface import (
    UserRepositoryInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.estado_de_la_entrada import estado_de_la_entrada


class GetCompetitionInviteCardUseCase:
    """
    Nombre, primer día, primer campo, tipo, plazas libres y estado: solo eso, también de
    una privada, para quien tiene el enlace. Abierta, con la regla de la entrada
    (`abierta_al_enlace`). Sin franjas, las plazas son las del máximo de jugadores; con
    ellas, el cupo es de las franjas y no se dice (como al entrar).
    """

    def __init__(
        self,
        uow: CompetitionUnitOfWorkInterface,
        plazo: PlazoDeInscripcion | None = None,
        *,
        usuarios: UserRepositoryInterface,
    ):
        self._uow = uow
        # Pasado el plazo de inscripción, aunque siga abierta, está cerrada (C2)
        self._plazo = plazo
        # Su correo verificado, para saber si quien mira ya está invitado
        self._usuarios = usuarios

    async def execute(
        self, request: GetCompetitionInviteCardRequestDTO
    ) -> CompetitionInviteCardDTO:
        """
        Raises:
            CompetitionNotFoundError: Si no existe
        """
        competition_id = request.competition_id
        # Sin `async with`: solo lee, y no confirma la transacción de quien llama (pedir el
        # enlace personal de una invitación la vuelve a leer con el destino bloqueado, ADR-067)
        competicion = await self._uow.competitions.find_by_id(CompetitionId(competition_id))
        if competicion is None:
            raise CompetitionNotFoundError(f"No existe la competición {competition_id}")
        aprobadas = await self._uow.enrollments.count_approved_by_competition(competicion.id)
        libres = (
            max(competicion.max_players - aprobadas, 0)
            if await manda_el_maximo(self._uow, competicion)
            else None
        )
        abierta = await abierta_al_enlace(self._uow, self._plazo, competicion)
        # La de una invitación personal, con sus reglas (ADR-067)
        a_la_invitacion = await abierta_a_la_invitacion(self._uow, self._plazo, competicion)
        invitado, cerrada, inscrito = await self._de_quien_mira(competicion.id, request.viewer_id)
        # Las personales pendientes y vigentes: cada una, el sitio de su enlace (ADR-067)
        personales = [
            PersonalInvitationSlotDTO(
                invitation_id=i.value, bound_user_id=quien.value if quien else None
            )
            for i, quien in await self._uow.invitations.find_open_personal_ids(
                competicion.id, ahora_utc_sin_zona()
            )
        ]
        campos = competicion.golf_courses
        return CompetitionInviteCardDTO(
            creator_id=competicion.creator_id.value,
            name=str(competicion.name),
            start_date=competicion.dates.start_date,
            golf_course_id=campos[0].golf_course_id.value if campos else None,
            tournament_type=competicion.tournament_type.value,
            free_places=libres,
            # Para quien el organizador quitó (sin invitación nueva), cerrada ya en la vista
            # previa, no al pulsar (2.ª pasada del Kind)
            state=estado_de_la_entrada(abierta=abierta and not cerrada, libres=libres),
            is_private=not competicion.accepts_enrollment_requests(),
            viewer_invited=invitado,
            personal_invitations=personales,
            personal_state=estado_de_la_entrada(abierta=a_la_invitacion, libres=libres),
            no_room_personal_invitations=[
                i.value
                for i in await self._uow.invitations.find_no_room_personal_ids(competicion.id)
            ],
            viewer_enrolled=inscrito,
        )

    async def _de_quien_mira(
        self, competition_id: CompetitionId, viewer_id: UUID | None
    ) -> tuple[bool, bool, bool]:
        """
        Si quien mira, con sesión, ya está invitado, si el enlace está cerrado para él (las
        mismas reglas que al entrar: `invitado_por_el_organizador`, `cerrada_para_el`) y si
        ya está inscrito.
        """
        if viewer_id is None:
            return False, False, False
        user_id = UserId(viewer_id)
        suya = await self._uow.enrollments.find_by_user_and_competition(user_id, competition_id)
        correo = await su_correo_verificado(self._usuarios, user_id)
        invitado = await invitado_por_el_organizador(
            self._uow,
            competition_id,
            user_id,
            correo,
            suya if suya is not None and suya.is_pending() else None,
            quitado_en=suya.removed_at if suya is not None else None,
        )
        cerrada = await cerrada_para_el(self._uow, competition_id, user_id, correo, suya, invitado)
        # Si ya juega (inscripción aprobada): quien usó su enlace personal y sigue (ADR-067)
        inscrito = suya is not None and suya.is_approved()
        return invitado, cerrada, inscrito
